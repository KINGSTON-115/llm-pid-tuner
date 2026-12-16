"""Isolated pre-run response for the standard thermal simulation."""
from core.buffer import AdvancedDataBuffer
from sim.model import CONTROL_INTERVAL, HeatingSimulator


def preview_response(setpoint, kp, ki, kd):
    """Simulate a fixed 60 s with no tuning, external connections or session events."""
    sim = HeatingSimulator(kp=kp, ki=ki, kd=kd, setpoint=setpoint)
    sim.set_setpoint(setpoint)
    steps = round(60 / CONTROL_INTERVAL)
    data = AdvancedDataBuffer(steps)
    for _ in range(steps):
        sim.compute_pid()
        sim.update()
        data.add(sim.get_data())
    return list(data.buffer), data.calculate_advanced_metrics()
