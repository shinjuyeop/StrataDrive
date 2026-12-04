"""Test-only Unix stream relay. Delay original normal Outputs on the NX-to-Host leg."""
import argparse
import asyncio
import csv
import struct
import time
from pathlib import Path

HEADER_BYTES = 43 * 8


async def serve(listen, upstream, delay_us, trace):
    finished = asyncio.get_running_loop().create_future()
    accepted = False

    async def connection(host_rx, host_tx):
        nonlocal accepted
        if accepted:
            host_tx.close()
            return
        accepted = True
        peer_tx = None
        try:
            peer_rx, peer_tx = await asyncio.open_unix_connection(upstream, limit=32768)
            queue = asyncio.Queue(16)
            async def to_peer():
                while data := await host_rx.read(16384):
                    peer_tx.write(data)
                    await peer_tx.drain()
                peer_tx.write_eof()

            async def from_peer():
                while True:
                    try:
                        head = await peer_rx.readexactly(2)
                    except asyncio.IncompleteReadError as e:
                        if e.partial:
                            raise
                        break
                    size, = struct.unpack(">H", head)
                    if not HEADER_BYTES <= size <= 16384:
                        raise ValueError("Plant record size")
                    raw = await peer_rx.readexactly(size)
                    kind, seq = struct.unpack_from(">QQ", raw, 8)
                    normal = kind == 4 and struct.unpack_from(">Q",raw,HEADER_BYTES+16)[0] == 1
                    received = time.monotonic_ns()
                    queue.put_nowait((head+raw,seq,received,delay_us*1000 if normal else 0))
                await queue.put(None)

            async def to_host(log):
                while (entry := await queue.get()) is not None:
                    data, seq, received, delay = entry
                    due = received + delay
                    while (remaining := due-time.monotonic_ns()) > 0:
                        await asyncio.sleep(remaining/1e9)
                    sent = time.monotonic_ns()
                    host_tx.write(data)
                    await host_tx.drain()
                    log.writerow((seq,received,delay,sent,queue.qsize()))
                host_tx.write_eof()

            with trace.open("x") as f:
                log = csv.writer(f)
                log.writerow(("seq","received","requested_delay","released","queued"))
                tasks = [asyncio.create_task(coro) for coro in (to_peer(), from_peer(), to_host(log))]
                try:
                    await asyncio.gather(*tasks)
                finally:
                    for task in tasks:
                        task.cancel()
                    await asyncio.gather(*tasks,return_exceptions=True)
        except Exception as e:
            finished.set_exception(e)
        else:
            finished.set_result(None)
        finally:
            host_tx.close()
            if peer_tx:
                peer_tx.close()

    async with await asyncio.start_unix_server(connection, listen, limit=32768):
        await finished


if __name__=="__main__":
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("listen",type=Path)
    p.add_argument("upstream",type=Path)
    p.add_argument("delay_us",type=int,choices=range(1,1001),metavar="1..1000")
    p.add_argument("trace",type=Path)
    a=p.parse_args()
    asyncio.run(serve(a.listen,a.upstream,a.delay_us,a.trace))
