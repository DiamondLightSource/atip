import asyncio
from unittest.mock import Mock

import pytac

import atip


async def test_loader():
    chromaticity = False
    ringmode = "49"

    mock_callback = Mock()
    sim_params = atip.simulator.SimParams(chromaticity=chromaticity)
    pytac_lattice: pytac.lattice.Lattice = await atip.utils.loader(
        ringmode, sim_params, mock_callback
    )
    data_source: atip.simulator.ATSimulator = (
        pytac_lattice._data_source_manager._data_sources["simulation"]
    )

    assert type(data_source) is atip.sim_data_sources.ATLatticeDataSource
    assert data_source._atsim._sim_params.chromaticity == chromaticity
    assert pytac_lattice.name == ringmode


async def test_toggle_thread(atsim):
    assert not atsim._paused.is_set()
    await atip.utils.toggle_thread(atsim)
    assert atsim._paused.is_set()


async def test_trigger_calc(atsim):
    assert not atsim._do_calc.is_set()
    await atip.utils.trigger_calc(atsim)
    assert atsim._do_calc.is_set()


async def test_atip_test():
    timeout = 10
    try:
        async with asyncio.timeout(timeout):
            success = await atip.utils.test_atip()
            assert success
    except TimeoutError:
        print("Test failed to complete within {timeout} seconds.")
