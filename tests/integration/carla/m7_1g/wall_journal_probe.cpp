// Isolated producer fixture. _exit simulates loss before orderly shutdown.
// The caller independently reopens SQLite and checks the surviving prefix.
#include "wall_journal.hpp"
#include <chrono>
#include <iostream>
#include <sqlite3.h>
#include <stdexcept>
#include <thread>
#include <unistd.h>
using namespace stratadrive;
int main(int argc, char **argv) try {
    if (argc != 3)
        return 1;
    const std::string mode = argv[1];
    m7_native::WallBridge bridge{};
    std::strcpy(bridge.run, "00000000-0000-0000-0000-000000000001");
    bridge.actor = bridge.session = bridge.generation = 1;
    m12::WallJournal journal(argv[2], bridge);
    m7_native::SharedReceipt receipt{};
    receipt.frame = 1;
    receipt.end = 10000000;
    receipt.means[319] = 1.25;
    receipt.coils = 3;
    m7_native::WallApplied applied{};
    applied.frame = applied.ticket = 1;
    applied.application = 42;
    m7_native::SharedProof state{};
    if (mode == "locked-writer") {
        sqlite3 *lock = nullptr;
        if (sqlite3_open_v2(argv[2], &lock, SQLITE_OPEN_READWRITE, nullptr) != SQLITE_OK ||
            sqlite3_exec(lock, "BEGIN IMMEDIATE", nullptr, nullptr, nullptr) != SQLITE_OK)
            throw std::runtime_error("fixture storage lock");
        bool rejected = false;
        try {
            for (unsigned n = 1; n <= 512; ++n) {
                receipt.frame = n;
                receipt.begin = (n - 1) * 10000000ULL;
                receipt.end = n * 10000000ULL;
                applied.frame = applied.ticket = n;
                state.energy_end = receipt.end;
                journal.observe(&receipt, &applied, state);
            }
        } catch (const std::runtime_error &) {
            rejected = true;
        }
        try {
            journal.finish();
        } catch (const std::runtime_error &) {
            rejected = true;
        }
        sqlite3_close(lock);
        return rejected && journal.durable_frame() == 0 ? 0 : 1;
    }
    if (mode != "receipt")
        state.energy_end = receipt.end;
    if (mode != "header")
        journal.observe(&receipt, &applied, state);
    if (mode == "duplicate") {
        try {
            journal.observe(&receipt, &applied, state);
        } catch (const std::runtime_error &) {
            try {
                journal.finish();
            } catch (const std::runtime_error &) {
                return 0;
            }
        }
        return 1;
    }
    if (mode == "clean") {
        journal.finish();
        return 0;
    }
    if (mode != "header" && mode != "receipt" && mode != "settled")
        return 1;
    // Parent signals only after an independent connection sees the expected row.
    std::cout << "ready" << std::endl;
    for (;;)
        pause();
} catch (const std::exception &e) {
    std::cerr << e.what() << '\n';
    return 1;
}
