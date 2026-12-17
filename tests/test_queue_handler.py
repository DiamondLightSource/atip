import asyncio
from unittest import mock

from atip.simulator import MAX_QUEUE_GATHER_TIME, QUEUE_GATHER_CUTOFF


async def test_queue_handler_loop(atsim, mocker):
    """Set a single item to the queue, check that the events and locks are updated
    correctly and that the item is processed after the QUEUE_GATHER_CUTOFF timeout
    expires."""
    mock_func = mock.Mock()
    pop_one_spy = mocker.spy(atsim, "_pop_one_from_queue")
    pop_many_spy = mocker.spy(atsim, "_pop_many_from_queue")

    # Cancel calculations to stop them interfering with timings
    atsim._calculation_task.cancel()

    assert atsim._lattice_change_queue.qsize() == 0
    assert atsim._up_to_date.is_set()
    assert not atsim._new_data_lock.locked()

    atsim.queue_set(mock_func, "test", 0)
    assert atsim._lattice_change_queue.qsize() == 1

    # Yield to let the queue be processed.
    await asyncio.sleep(0)

    assert atsim._lattice_change_queue.qsize() == 0
    assert not atsim._up_to_date.is_set()
    assert atsim._new_data_lock.locked()
    pop_one_spy.assert_called_once()
    pop_many_spy.assert_called_once()
    mock_func.assert_not_called()

    # Yield to allow the gather timeout to expire.
    await asyncio.sleep(QUEUE_GATHER_CUTOFF)

    mock_func.assert_called_once_with("test", 0)
    assert pop_one_spy.call_count == 2
    assert atsim._do_calc.is_set()
    assert not atsim._new_data_lock.locked()


async def test_queue_handler_max_timeout_expired(atsim, caplog):
    """Continuously add item sto the queue until the timeout has expired. Check that
    the correct warning has been logged and that all changes are still applied."""
    set_interval = (QUEUE_GATHER_CUTOFF / MAX_QUEUE_GATHER_TIME) / 2
    num_sets = (1 / set_interval) * 2
    mock_func = mock.Mock()

    i = 0
    while i < num_sets:
        i = i + 1
        atsim.queue_set(mock_func, "test", 0)
        await asyncio.sleep(set_interval)

    assert (
        f"Forcing recalculation after {MAX_QUEUE_GATHER_TIME} seconds. Some requested "
        "simulation changes may have been lost." in caplog.messages
    )

    # Allow some time for any sets which werent processed before the timeout expired,
    # to be processed on the next loop. Most of this time is spent waiting for the
    # cuttoff timeout to expire.
    await asyncio.sleep(QUEUE_GATHER_CUTOFF * 2)

    assert mock_func.call_count == num_sets
