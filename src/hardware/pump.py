from gpiozero import OutputDevice

import logging
import threading
import time

log = logging.getLogger(__name__)

class WaterPump:
    def __init__(self, pin: int, name: str = "pump", max_runtime: float = 30.0) -> None:
        # Validate if the pump is valid
        if pin < 0: 
            print(f"Pin {pin} is not valid.")
        if max_runtime <= 0:
            raise ValueError("max_runtime must be greater than 0")
        self.name = name
        self.max_runtime = max_runtime
        self._relay = OutputDevice(pin, active_high=True, initial_value=False)

    @property
    def is_running(self) -> bool:
        return bool(self._relay.value)

    def run(self, seconds: float) -> float:
        """
        Run the pump for a specified amount of seconds. The cap is "max_runtime"
        """
        if seconds <= 0:
            return 0.0
        if seconds > self.max_runtime:
            log.warning(
                "%s: %.1f s requested, capped at %.1f s",
                self.name, seconds, self.max_runtime,
            )
            seconds = self.max_runtime

        log.info("%s on for %.1f s", self.name, seconds)
        start = time.monotonic()
        self._relay.on()
        try:
            time.sleep(seconds)
        finally:
            self._relay.off()
            ran = time.monotonic() - start
            log.info("%s off after %.1f s", self.name, ran)
        return ran

    def close(self) -> None:
        """Make sure the pump is off and release the GPIO pin."""
        self._relay.off()
        self._relay.close()

    def close(self) -> None:
        """Make sure the pump is off and release the GPIO pin."""
        self._relay.off()
        self._relay.close()

    def __enter__(self) -> "WaterPump":
        return self

    def __exit__(self, *exc) -> None:
        self.close()
