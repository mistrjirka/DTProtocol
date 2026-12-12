"""Generate dedicated PlatformIO projects. Never touch the normal board builds."""

import shutil
import sys
from pathlib import Path

here = Path(__file__).resolve().parent
dtp = here.parent
for typ in sys.argv[1:] or ["heltec", "watch", "rp2040"]:
    src = dtp.parent / ("Picopod-" + typ + "-audit")
    dst = dtp.parent / ("rf-" + typ)

    def copy(a, b):
        if a.is_dir():
            shutil.copytree(
                a, b, dirs_exist_ok=True, ignore=shutil.ignore_patterns(".git")
            )
        else:
            shutil.copy2(a, b)

    (dst / "src").mkdir(exist_ok=True, parents=True)
    lib = dst / "lib/DTProtocol"
    lib.mkdir(parents=True, exist_ok=True)
    for x in ("lib", "include", "library.json"):
        copy(dtp / x, lib / x)
    for x in ["boards", "board", "extras", "lib/LilyGoWatchLocal", ".pio/libdeps"]:
        if (src / x).exists() and not (dst / x).exists():
            copy(src / x, dst / x)
    cfg = (src / "platformio.ini").read_text()
    if typ == "watch":
        cfg = (
            cfg.replace("src_dir = lorawatch/", "")
            .replace("build_src_filter =", ";")
            .replace("+<picowatch.cpp>", "")
            .replace("+<watch/setup/watch_setup.cpp>", "")
        )
    elif typ == "heltec":
        cfg = cfg.replace("ARDUINO_USB_CDC_ON_BOOT=1", "ARDUINO_USB_CDC_ON_BOOT=0")
    cfg = cfg.replace("build_flags =", "build_flags =\n    -DBENCH_" + typ.upper())
    (dst / "platformio.ini").write_text(cfg)
    copy(here / "firmware.cpp", dst / "src/main.cpp")

    def patch(file, a, b):
        p = lib / file
        t = p.read_text()
        assert t.count(a) == 1, a
        p.write_text(t.replace(a, b))

    patch(
        "include/mac.h",
        "#define DEFAULT_SYNC_WORD RADIOLIB_SX126X_SYNC_WORD_PRIVATE",
        "#define DEFAULT_SYNC_WORD 0x56",
    )
    f = "lib/mac/mac.cpp"
    patch(
        f,
        "State MAC::state",
        "extern bool acceptBench(uint16_t, uint16_t, int, float);\nextern bool chargeBench(uint16_t,uint16_t,uint8_t);\nState MAC::state",
    )
    patch(
        f,
        "  if ((packet->target == BROADCAST",
        """  if (crcCalculated != crcReceived || !acceptBench(packet->sender, length, module.getRSSI(), module.getSNR())) { free(packet); return; }
  if ((packet->target == BROADCAST""",
    )
    patch(
        f,
        "  if (!setMode(SENDING, true))",
        "  if (!chargeBench(target,finalPacketLength,(size >= 4 && packet->data[0] <= 1) ? packet->data[3] : 0)) {free(packet);return MAC_SEND_DUTY_CYCLE;}\n  if (!setMode(SENDING, true))",
    )
    patch(
        f,
        "    module.finishTransmit();",
        '    Serial.printf("DONE %lu\\n",(unsigned long)micros());\n    module.finishTransmit();',
    )
