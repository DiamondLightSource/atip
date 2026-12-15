import asyncio

import pytac

import atip


async def test_atip_lattice_setpoint_performance(at_sim_lattice):
    """Test that the time between setting a number of lattice values and all setpoints
    having been applied to the AT lattice is fast."""

    time_threshold = 1.5
    num_sets = 100000
    atsim: atip.simulator.ATSimulator = (
        at_sim_lattice._data_source_manager._data_sources["simulation"]._atsim
    )
    # Cancel calculations to stop them interfering with timings
    atsim._calculation_task.cancel()

    assert atsim._lattice_change_queue.empty()
    assert not atsim._do_calc.is_set()

    vstr = at_sim_lattice.get_elements("vstr")[0]
    try:
        async with asyncio.timeout(time_threshold):
            for _ in range(num_sets):
                await vstr.set_value("y_kick", 1, data_source=pytac.SIM)
            assert atsim._lattice_change_queue.qsize() == num_sets
            while not atsim._do_calc.is_set():
                await asyncio.sleep(0)
    except TimeoutError:
        pass

    assert atsim._lattice_change_queue.empty(), (
        f"Queue not empty after {time_threshold} seconds"
    )
    assert atsim._do_calc.is_set(), (
        f"Changes not applied after {time_threshold} seconds"
    )
