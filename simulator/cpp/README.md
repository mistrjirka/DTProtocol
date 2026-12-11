# Real C++ host backend

This backend executes the production `DTPK.cpp`, `CrystDatabase.cpp`, `lcmm.cpp`, and `mathextension.cpp` on a normal host compiler.

Only Arduino/MAC/RadioLib are replaced by a host shim. Each emulated device is a separate process because the production stack uses process-global singletons. Python owns the RF environment and therefore can independently change links, power state, loss, delays, and eventually mobility without asking the firmware state machine for permission.

## Build

```bash
cmake -S simulator/cpp -B simulator/cpp/build
cmake --build simulator/cpp/build
python -m pytest simulator/tests/test_cpp_backend.py -q -rxX
```

Sanitizers:

```bash
cmake -S simulator/cpp -B simulator/cpp/build-asan -DDTP_HOST_SANITIZERS=ON
cmake --build simulator/cpp/build-asan
DTP_CPP_NODE="$PWD/simulator/cpp/build-asan/dtprotocol_host_node" \
  python -m pytest simulator/tests/test_cpp_backend.py -q -rxX
```

ASan/UBSan are mandatory gates in the current workflow. Native contracts also compile production MAC and BLE code against small platform stubs. The stubs test state/API behavior, not physical radio or Bluetooth performance.

## Boundary

Currently real: DTPK, CrystDatabase, LCMM, MathExtension.

Currently simulated: MCU clock/RNG, MAC state/IRQ boundary, RadioLib/SX1262, propagation/collisions/environment.

The Python and C++ adapters share the environment kernel. The timed C++ overlay models clear-channel radio delays. It cannot pause the synchronous fake MAC to reproduce busy-CCA interrupts. See `../SIMULATOR_VALIDATION.md` for the fidelity boundary.

The runner stores an encoded routing-state blob and supports `PERSISTENT_STATE`, `STATE_WRITES` and `STORAGE_FAIL`. The adapter carries committed state across reboot; successful storage takes zero simulated time. See `../../formal/README.md` for the device-storage contract.
