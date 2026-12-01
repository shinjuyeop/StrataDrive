"""Bounded lossless raw recording into immutable tar shards during endurance runs."""
import ctypes
import ctypes.util
import hashlib
import io
import os
from pathlib import Path
import queue
import tarfile
import threading
import time

from PIL import Image

from physical_ai.perception.render_provenance_v1 import RetainedCameraBuffer


class Zstd:
    def __init__(self):
        self.buffers=threading.local()
        self.lib=ctypes.CDLL(ctypes.util.find_library('zstd'))
        self.lib.ZSTD_compressBound.argtypes=[ctypes.c_size_t];self.lib.ZSTD_compressBound.restype=ctypes.c_size_t
        self.lib.ZSTD_compress.argtypes=[ctypes.c_void_p,ctypes.c_size_t,ctypes.c_void_p,ctypes.c_size_t,ctypes.c_int]
        self.lib.ZSTD_compress.restype=ctypes.c_size_t
        self.lib.ZSTD_decompress.argtypes=[ctypes.c_void_p,ctypes.c_size_t,ctypes.c_void_p,ctypes.c_size_t]
        self.lib.ZSTD_decompress.restype=ctypes.c_size_t
        self.lib.ZSTD_isError.argtypes=[ctypes.c_size_t];self.lib.ZSTD_isError.restype=ctypes.c_uint

    def compress(self,raw):
        required=self.lib.ZSTD_compressBound(len(raw))
        buffer=getattr(self.buffers,'compress',None)
        if buffer is None or len(buffer)<required:
            buffer=ctypes.create_string_buffer(required);self.buffers.compress=buffer
        size=self.lib.ZSTD_compress(buffer,len(buffer),raw,len(raw),1)
        if self.lib.ZSTD_isError(size):raise ValueError('zstd compression')
        return ctypes.string_at(buffer,size)

    def decompress(self,raw,size):
        buffer=ctypes.create_string_buffer(size)
        result=self.lib.ZSTD_decompress(buffer,size,raw,len(raw))
        if self.lib.ZSTD_isError(result) or result!=size:raise ValueError('zstd original size')
        return buffer.raw


class ShuffledLz4:
    """One lossless Blosc block per BGRA image, with one CPU worker per call."""

    def __init__(self):
        self.lib = ctypes.CDLL('libblosc.so.1')
        size, ptr, integer = ctypes.c_size_t, ctypes.c_void_p, ctypes.c_int
        self.lib.blosc_compress_ctx.argtypes = [integer, integer, size, size, ptr, ptr, size,
                                                ctypes.c_char_p, size, integer]
        self.lib.blosc_cbuffer_validate.argtypes = [ptr, size, ctypes.POINTER(size)]
        self.lib.blosc_decompress_ctx.argtypes = [ptr, ptr, size, integer]
        self.buffers = threading.local()

    def compress(self, raw):
        required = len(raw) + 16  # BLOSC_MAX_OVERHEAD
        buf = getattr(self.buffers, 'encoded', None)
        if buf is None or len(buf) < required:
            buf = self.buffers.encoded = ctypes.create_string_buffer(required)
        size = self.lib.blosc_compress_ctx(1, 1, 4, len(raw), raw, buf, len(buf), b'lz4', 0, 1)
        if not 0 < size <= required:
            raise ValueError('lossless BGRA compression failed')
        return buf[:size]

    def decompress(self, stored, size):
        decoded = ctypes.c_size_t()
        if (not 0 < size <= 2560 * 1536 * 4 or len(stored) < 16
                or self.lib.blosc_cbuffer_validate(stored, len(stored), ctypes.byref(decoded)) != 0
                or decoded.value != size):
            raise ValueError('invalid lossless BGRA block')
        buf = ctypes.create_string_buffer(size)
        if self.lib.blosc_decompress_ctx(stored, buf, size, 1) != size:
            raise ValueError('lossless BGRA decompression failed')
        return buf.raw


def compressed_codec(name):
    if name == 'zstd1':
        return Zstd()
    if name == 'blosc-lz4-shuffle':
        return ShuffledLz4()
    raise ValueError('unknown lossless encoding')


def digest(raw):return hashlib.sha256(raw).hexdigest()

def rgb_digest(raw,row):
    rgb=Image.frombytes('RGB',(row['width'],row['height']),raw,'raw','BGRX').tobytes()
    return digest(rgb)


class ShardRecorder:
    """Two workers, queue8, no discarded real frames, finite bytes/frame budget."""
    def __init__(self,root,max_frames,max_bytes,*,capacity=8,shard_bytes=256*1024**2,codec=None,encoding='zstd1',release_cache=False,defer_rgb_hash=False):
        if not 1<=capacity<=16 or not 1<=max_frames<=6400 or max_bytes<=0 or shard_bytes<=0:
            raise ValueError('finite recorder budget')
        self.root=Path(root);self.root.mkdir(parents=True,exist_ok=True)
        if encoding not in ('zstd1','bgra','blosc-lz4-shuffle'):raise ValueError('declared lossless encoding')
        if defer_rgb_hash and encoding!='bgra':raise ValueError('deferred RGB audit requires original BGRA shards')
        self.encoding=encoding
        self.defer_rgb_hash=defer_rgb_hash
        self.max_frames,self.max_bytes=max_frames,max_bytes
        self.shard_bytes=shard_bytes;self.codec=codec or (compressed_codec(encoding) if encoding!='bgra' else None);self.queue=queue.Queue(capacity)
        self.lock=threading.Lock();self.records=[];self.errors=[];self.overflow=[];self.archives=[]
        self.offered=0;self.peak=0;self.closed=False;self.total=0;self.current=None;self.archive_bytes=0
        self.cache=None
        if release_cache:
            if encoding!='bgra':raise ValueError('explicit raw shard cache release only')
            from recording_cache_v1 import CacheRelease
            self.cache=CacheRelease()
        self.threads=[threading.Thread(target=self.run,name=f'lossless-shard-{i}',daemon=True) for i in range(2)]
        for thread in self.threads:thread.start()

    def offer(self,row,raw):
        retained = type(raw) is RetainedCameraBuffer and self.defer_rgb_hash
        if self.closed or (type(raw) is not bytes and not retained) or type(row.get('frame')) is not int or row['frame']<=0:
            raise ValueError('open recorder with immutable frame')
        self.offered+=1
        if self.offered>self.max_frames:
            self.overflow.append(row['frame']);self.write(dict(row),raw);return False
        try:
            self.queue.put_nowait((dict(row),raw));self.peak=max(self.peak,self.queue.qsize());return True
        except queue.Full:
            # Only the renderer callback waits on emergency preservation. This
            # marks FAIL; the physical owner never waits on this recorder.
            self.overflow.append(row['frame']);self.write(dict(row),raw);return False

    def write(self,row,raw):
        try:
            pixels=raw.view if type(raw) is RetainedCameraBuffer else raw
            begin=time.monotonic_ns();cpu_begin=time.thread_time_ns();stored=self.codec.compress(pixels) if self.encoding!='bgra' else pixels
            compressed=time.monotonic_ns();cpu_compressed=time.thread_time_ns()
            raw_digest=digest(pixels)
            item=dict(row,path=f"{row['frame']}.bgra"+{'zstd1':'.zst','blosc-lz4-shuffle':'.blosc','bgra':''}[self.encoding],codec=self.encoding,raw_bytes=len(pixels),
                stored_bytes=len(stored),stored_sha256=raw_digest if stored is pixels else digest(stored),bgra_sha256=raw_digest,
                write_begin_ns=begin)
            if not self.defer_rgb_hash:
                item['rgb_sha256']=rgb_digest(pixels,row)
            if os.environ.get('STRATADRIVE_M10_PROFILE')=='1':
                item['profile']=dict(thread_id=threading.get_native_id(),compression_ns=compressed-begin,
                    compression_cpu_ns=cpu_compressed-cpu_begin,hash_conversion_ns=time.monotonic_ns()-compressed,
                    hash_conversion_cpu_ns=time.thread_time_ns()-cpu_compressed)
            with self.lock:
                if self.current is None or self.archive_bytes+len(stored)>self.shard_bytes:
                    self.close_shard()
                    name=f'raw-camera-{len(self.archives)+1:03d}.tar';self.archives.append(name)
                    self.current=tarfile.open(self.root/name,'x');self.archive_bytes=0
                info=tarfile.TarInfo(item['path']);info.size=len(stored);info.mtime=0
                self.current.addfile(info,io.BytesIO(stored));self.archive_bytes+=len(stored);self.total+=len(stored)
                item.update(archive=self.archives[-1],write_end_ns=time.monotonic_ns());self.records.append(item)
                if self.total>self.max_bytes:self.errors.append('declared stored-byte budget exceeded')
        except Exception as error:
            with self.lock:self.errors.append(f'{type(error).__name__}: {error}')

    def run(self):
        from endurance_host_v1 import mark_thread
        mark_thread('m10-recorder')
        while True:
            value=self.queue.get()
            try:
                if value is None:return
                self.write(*value)
            finally:self.queue.task_done()

    def close_shard(self):
        if self.current:
            self.current.close();self.current=None
            if self.cache:self.cache.offer(self.root/self.archives[-1])

    def close(self,timeout=30):
        self.closed=True;until=time.monotonic()+timeout
        for _ in self.threads:
            try:self.queue.put(None,timeout=max(0,until-time.monotonic()))
            except queue.Full:return False
        for thread in self.threads:thread.join(max(0,until-time.monotonic()))
        stopped=not any(t.is_alive() for t in self.threads)
        if stopped:
            self.close_shard()
            if self.cache:stopped=self.cache.close(until)
        if stopped and self.defer_rgb_hash:
            reader=RawReader(self.root)
            try:
                for row in self.records:
                    raw=reader.read(row)  # checks the original BGRA digest and byte count
                    row['rgb_sha256']=rgb_digest(raw,row)
            except Exception as error:
                self.errors.append(f'{type(error).__name__}: {error}')
                return False
            finally:
                reader.close()
        return stopped

    def report(self):
        with self.lock:
            return dict(mode={'zstd1':'bounded-zstd-shards','blosc-lz4-shuffle':'bounded-blosc-shards','bgra':'bounded-bgra-shards'}[self.encoding],offered=self.offered,records=sorted(self.records,key=lambda x:x['frame']),
                capacity=self.queue.maxsize,workers=2,peak_queue_frames=self.peak,stored_bytes=self.total,
                max_frames=self.max_frames,max_stored_bytes=self.max_bytes,archives=list(self.archives),
                errors=list(self.errors),overflow=list(self.overflow),
                deferred_rgb_hash=self.defer_rgb_hash,
                cache_release=self.cache.report() if self.cache else dict(enabled=False),
                stopped=not any(t.is_alive() for t in self.threads) and (not self.cache or not self.cache.thread.is_alive()))

    def failed(self):
        with self.lock:return bool(self.errors or self.overflow or (self.cache and self.cache.errors))


class RawReader:
    def __init__(self,root):self.root=Path(root);self.archive=None;self.name=None;self.codecs={}
    def read(self,row):
        if self.name!=row['archive']:
            self.close();self.name=row['archive'];self.archive=tarfile.open(self.root/self.name)
        stored=self.archive.extractfile(row['path']).read()
        if len(stored)!=row['stored_bytes'] or digest(stored)!=row['stored_sha256']:raise ValueError('stored raw identity')
        if row['codec']!='bgra':
            name=row['codec']
            if name not in self.codecs:self.codecs[name]=compressed_codec(name)
            return self.codecs[name].decompress(stored,row['raw_bytes'])
        if row['codec']=='bgra' and len(stored)==row['raw_bytes']:return stored
        raise ValueError('declared raw encoding/size')
    def close(self):
        if self.archive:self.archive.close();self.archive=None
