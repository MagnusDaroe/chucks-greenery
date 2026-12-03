from hardware.pump import WaterPump

if __name__ == "__main__":
    with WaterPump(pin=27, name="chili pump", max_runtime=10) as chili_pump:
        chili_pump.run(3)