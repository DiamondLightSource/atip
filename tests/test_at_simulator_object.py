import asyncio
from unittest import mock

import at
import numpy
import pytest
from pytac.exceptions import DataSourceException, FieldException
from scipy.constants import speed_of_light

import atip
from atip.simulator import calculate_optics


def _check_initial_phys_data(atsim, initial_phys_data):
    numpy.testing.assert_almost_equal(
        initial_phys_data["emitXY"][0], atsim.get_emittance("x"), decimal=3
    )
    numpy.testing.assert_almost_equal(
        initial_phys_data["emitXY"][1], atsim.get_emittance("y"), decimal=3
    )
    numpy.testing.assert_almost_equal(
        initial_phys_data["tune"][0], atsim.get_tune("x"), decimal=3
    )
    numpy.testing.assert_almost_equal(
        initial_phys_data["tune"][1], atsim.get_tune("y"), decimal=3
    )
    numpy.testing.assert_almost_equal(
        initial_phys_data["chromaticity"][0], atsim.get_chromaticity("x"), decimal=3
    )
    numpy.testing.assert_almost_equal(
        initial_phys_data["chromaticity"][1], atsim.get_chromaticity("y"), decimal=3
    )
    numpy.testing.assert_almost_equal(
        initial_phys_data["closed_orbit"][0], atsim.get_orbit("x"), decimal=3
    )
    numpy.testing.assert_almost_equal(
        initial_phys_data["closed_orbit"][1], atsim.get_orbit("px"), decimal=3
    )
    numpy.testing.assert_almost_equal(
        initial_phys_data["closed_orbit"][2], atsim.get_orbit("y"), decimal=3
    )
    numpy.testing.assert_almost_equal(
        initial_phys_data["closed_orbit"][3], atsim.get_orbit("py"), decimal=3
    )
    numpy.testing.assert_almost_equal(
        initial_phys_data["dispersion"], atsim.get_dispersion()[-1], decimal=3
    )
    numpy.testing.assert_almost_equal(
        initial_phys_data["s_pos"], atsim.get_s(), decimal=3
    )
    numpy.testing.assert_almost_equal(
        initial_phys_data["alpha"], atsim.get_alpha()[-1], decimal=3
    )
    numpy.testing.assert_almost_equal(
        initial_phys_data["beta"], atsim.get_beta()[-1], decimal=3
    )
    numpy.testing.assert_almost_equal(
        initial_phys_data["m66"], atsim.get_m66()[-1], decimal=3
    )
    numpy.testing.assert_almost_equal(
        initial_phys_data["mu"], atsim.get_mu()[-1], decimal=3
    )
    numpy.testing.assert_almost_equal(
        initial_phys_data["rad_int"], atsim.get_radiation_integrals(), decimal=3
    )


def test_ATSimulator_creation(atsim, initial_phys_data):
    # Check initial state of events and locks.
    assert not atsim._pause.is_set()
    assert not atsim._resume.is_set()
    assert not atsim._do_calc.is_set()
    assert not atsim._new_data_lock.locked()
    assert atsim._up_to_date.is_set()
    assert atsim._lattice_change_queue.empty()
    # Check physics data is initially calculated correctly.
    _check_initial_phys_data(atsim, initial_phys_data)


async def test_recalculate_phys_data_queue(atsim):
    elem_ds = mock.Mock()
    assert atsim._up_to_date.is_set()
    atsim.queue_set(elem_ds._make_change, "a_field", 12)
    # Sleep to let the queue_handling thread see the change and clear _up_to_date
    await asyncio.sleep(0)
    assert not atsim._up_to_date.is_set()
    await atsim.wait_for_calculations()
    elem_ds._make_change.assert_called_once_with("a_field", 12)
    assert atsim._up_to_date.is_set()


async def test_pause_calculations(atsim):
    elem_ds = mock.Mock()
    atsim.pause_calculations()
    atsim.queue_set(elem_ds._make_change, "a_field", 12)
    # Wait for the queue to be drained
    await asyncio.sleep(0.1)
    # Queue emptied even though paused.
    assert atsim._lattice_change_queue.empty()
    elem_ds._make_change.assert_called_once_with("a_field", 12)
    # Calculation not updated because paused.
    assert not atsim._up_to_date.is_set()
    await atsim.unpause_calculations()
    await atsim.trigger_calculation()
    await atsim.wait_for_calculations()
    # Calculation now updated.
    assert atsim._up_to_date.is_set()


async def test_pop_one_from_queue(atsim):
    # Stop the calculation thread from emptying the queue
    atsim.pause_calculations()
    # Add something to the queue
    elem_ds = mock.Mock()
    atsim.queue_set(elem_ds._make_change, "a_field", 12)
    # Make sure it's on the queue and hasn't already been gathered
    assert not atsim._lattice_change_queue.empty()
    # Gather it off the queue and check that our mock change has been called correctly
    await atsim._pop_one_from_queue()
    assert atsim._lattice_change_queue.empty()


async def test_recalculate_phys_data(atsim, initial_phys_data):
    _check_initial_phys_data(atsim, initial_phys_data)
    # Check that errors raised inside thread are converted to warnings.
    atsim._at_lat[4].PolynomB[0] = 1.0e10

    # Set required flags to make the recalculation happen
    atsim._up_to_date.clear()
    atsim._do_calc.set()

    with pytest.warns(at.AtWarning):
        await atsim.wait_for_calculations()

    atsim._at_lat[4].PolynomB[0] = 0.0
    # Set corrector x_kick but on a sextupole as no correctors in test ring
    atsim._at_lat[7].PolynomB[0] = -7.0e-5
    # Set corrector y_kick but on a sextupole as no correctors in test ring
    atsim._at_lat[7].PolynomA[0] = 7.0e-5
    # Set quadrupole b1
    atsim._at_lat[4].PolynomB[1] = -0.8
    # Set skew quadrupole a1
    atsim._at_lat[10].PolynomA[1] = 2.25e-3
    # Set sextupole b2
    atsim._at_lat[7].PolynomB[2] = 10

    atsim._up_to_date.clear()
    atsim._do_calc.set()

    # Wait for queue to be processed
    await atsim.wait_for_calculations()

    # Get the applicable physics data
    orbit = [atsim.get_orbit("x")[0], atsim.get_orbit("y")[0]]
    chrom = [atsim.get_chromaticity("x"), atsim.get_chromaticity("y")]
    tune = [atsim.get_tune("x"), atsim.get_tune("y")]
    emit = [atsim.get_emittance("x"), atsim.get_emittance("y")]
    # Check the results against known values
    numpy.testing.assert_almost_equal(
        orbit, [5.18918914e-06, -8.92596857e-06], decimal=3
    )
    numpy.testing.assert_almost_equal(chrom, [1.89, 4.64], decimal=2)
    numpy.testing.assert_almost_equal(tune, [0.133, 0.307], decimal=3)
    numpy.testing.assert_almost_equal(emit, [1.34308653e-10, 3.74339964e-13], decimal=3)


async def test_ohmi_envelope_with_emittance_enabled(atsim):
    atsim._at_lat.ohmi_envelope = mock.Mock()
    # Check emittance data is intially there
    assert len(atsim._lattice_data.emittance) == 3
    assert atsim._sim_params.emittance
    # Check that ohmi_envelope is called when emittance is True
    calculate_optics(atsim._at_lat, atsim._rp, atsim._sim_params)
    atsim._at_lat.ohmi_envelope.assert_called_once()


async def test_ohmi_envelope_with_emittance_disabled(atsim):
    atsim._sim_params = atip.simulator.SimParams(emittance=False)
    assert not atsim._sim_params.emittance
    atsim._at_lat.ohmi_envelope = mock.Mock()
    lattice_data = calculate_optics(atsim._at_lat, atsim._rp, atsim._sim_params)
    # Check that ohmi_envelope isn't called when emittance is False and that
    # there isn't any emittance data
    atsim._at_lat.ohmi_envelope.assert_not_called()
    assert len(lattice_data.emittance) == 0


async def test_toggle_calculations_and_wait_for_calculations(atsim, initial_phys_data):
    assert not atsim._pause.is_set()
    await atsim.toggle_calculations()
    assert atsim._pause.is_set()
    await atsim.toggle_calculations()
    assert not atsim._pause.is_set()

    # pause > make a change > check no calc > unpause > check calc
    await atsim.toggle_calculations()
    # Kick quadrupole
    atsim._at_lat[4].PolynomB[1] = -0.8
    atsim.queue_set(mock.Mock(), "f", 0)
    await asyncio.sleep(0)

    assert await atsim.wait_for_calculations(2) is False
    _check_initial_phys_data(atsim, initial_phys_data)

    await atsim.toggle_calculations()
    atsim.queue_set(mock.Mock(), "f", 0)
    await asyncio.sleep(0)

    assert await atsim.wait_for_calculations() is True
    # Physics data has changed.
    with pytest.raises(AssertionError):
        _check_initial_phys_data(atsim, initial_phys_data)


async def test_recalculate_phys_data_callback(at_lattice):
    # Check ATSimulator is created successfully if no callback.
    await atip.simulator.ATSimulator.create(at_lattice)
    # Check non-callable callback argument raises TypeError.
    with pytest.raises(TypeError):
        await atip.simulator.ATSimulator.create(at_lattice, callback="")
    callback_func = mock.AsyncMock()
    atsim = await atip.simulator.ATSimulator.create(at_lattice, callback=callback_func)
    atsim.queue_set(mock.Mock(), "f", 0)
    await asyncio.sleep(0)
    await atsim.wait_for_calculations()
    callback_func.assert_called_once_with()


def test_get_at_element(atsim, at_lattice):
    assert atsim.get_at_element(1) == at_lattice[0]


def test_get_at_lattice(atsim, at_lattice):
    for elem1, elem2 in zip(atsim.get_at_lattice(), atsim._at_lat, strict=False):
        assert elem1 == elem2


def test_get_s(mocked_atsim, at_lattice):
    numpy.testing.assert_almost_equal(
        mocked_atsim.get_s(),
        numpy.array([0.1 * (i + 1) for i in range(len(at_lattice))]),
    )


def test_get_total_bend_angle(ba_atsim):
    assert ba_atsim.get_total_bend_angle() == numpy.degrees(0.5)


def test_get_total_absolute_bend_angle(ba_atsim):
    assert ba_atsim.get_total_absolute_bend_angle() == numpy.degrees(2.1)


def test_get_energy(mocked_atsim):
    assert mocked_atsim.get_energy() == 5


def test_get_tune(mocked_atsim):
    numpy.testing.assert_almost_equal(mocked_atsim.get_tune(), [0.14, 0.12])
    numpy.testing.assert_almost_equal(mocked_atsim.get_tune("x"), 0.14)
    numpy.testing.assert_almost_equal(mocked_atsim.get_tune("y"), 0.12)
    with pytest.raises(FieldException):
        mocked_atsim.get_tune("not_a_field")


def test_get_chromaticity(mocked_atsim):
    numpy.testing.assert_equal(mocked_atsim.get_chromaticity(), [2, 1])
    assert mocked_atsim.get_chromaticity("x") == 2
    assert mocked_atsim.get_chromaticity("y") == 1
    with pytest.raises(FieldException):
        mocked_atsim.get_chromaticity("not_a_field")


def test_get_orbit(mocked_atsim, at_lattice):
    all_orbit = numpy.ones((len(at_lattice), 4)) * numpy.array([[0.6, 57, 0.2, 9]])
    numpy.testing.assert_almost_equal(mocked_atsim.get_orbit(), all_orbit)
    numpy.testing.assert_almost_equal(mocked_atsim.get_orbit("x"), all_orbit[:, 0])
    numpy.testing.assert_almost_equal(mocked_atsim.get_orbit("px"), all_orbit[:, 1])
    numpy.testing.assert_almost_equal(mocked_atsim.get_orbit("y"), all_orbit[:, 2])
    numpy.testing.assert_almost_equal(mocked_atsim.get_orbit("py"), all_orbit[:, 3])
    with pytest.raises(FieldException):
        mocked_atsim.get_orbit("not_a_field")


def test_get_dispersion(mocked_atsim, at_lattice):
    all_eta = numpy.ones((len(at_lattice), 4)) * numpy.array([[8.8, 1.7, 23, 3.5]])
    numpy.testing.assert_almost_equal(mocked_atsim.get_dispersion(), all_eta)
    numpy.testing.assert_almost_equal(mocked_atsim.get_dispersion("x"), all_eta[:, 0])
    numpy.testing.assert_almost_equal(mocked_atsim.get_dispersion("px"), all_eta[:, 1])
    numpy.testing.assert_almost_equal(mocked_atsim.get_dispersion("y"), all_eta[:, 2])
    numpy.testing.assert_almost_equal(mocked_atsim.get_dispersion("py"), all_eta[:, 3])
    with pytest.raises(FieldException):
        mocked_atsim.get_dispersion("not_a_field")


def test_get_alpha(mocked_atsim, at_lattice):
    numpy.testing.assert_almost_equal(
        mocked_atsim.get_alpha(),
        (numpy.ones((len(at_lattice), 2)) * numpy.array([-0.03, 0.03])),
    )


def test_get_beta(mocked_atsim, at_lattice):
    numpy.testing.assert_almost_equal(
        mocked_atsim.get_beta(),
        (numpy.ones((len(at_lattice), 2)) * numpy.array([9.6, 6])),
    )


def test_get_mu(mocked_atsim, at_lattice):
    numpy.testing.assert_almost_equal(
        mocked_atsim.get_mu(),
        (numpy.ones((len(at_lattice), 2)) * numpy.array([176, 82])),
    )


def test_get_m66(mocked_atsim, at_lattice):
    numpy.testing.assert_almost_equal(
        mocked_atsim.get_m66(),
        (numpy.ones((len(at_lattice), 6, 6)) * numpy.eye(6) * 0.8),
    )


def test_get_emittance(mocked_atsim):
    assert mocked_atsim._sim_params.emittance
    numpy.testing.assert_equal(mocked_atsim.get_emittance(), [1.4, 0.45])
    assert mocked_atsim.get_emittance("x") == 1.4
    assert mocked_atsim.get_emittance("y") == 0.45
    with pytest.raises(FieldException):
        mocked_atsim.get_emittance("not_a_field")


def test_get_emittance_with_emittance_disabled(mocked_atsim):
    assert mocked_atsim._sim_params.emittance
    mocked_atsim._sim_params = atip.simulator.SimParams(emittance=False)
    assert not mocked_atsim._sim_params.emittance
    with pytest.raises(DataSourceException):
        mocked_atsim.get_emittance()


def test_get_radiation_integrals(mocked_atsim):
    numpy.testing.assert_equal(
        numpy.array([1, 2, 3, 4, 5]), mocked_atsim.get_radiation_integrals()
    )


def test_get_momentum_compaction(mocked_atsim, at_lattice):
    numpy.testing.assert_almost_equal(
        mocked_atsim.get_momentum_compaction(),
        0.0045641,
    )


def test_get_energy_spread(mocked_atsim, at_lattice):
    numpy.testing.assert_almost_equal(
        3.709154355564931e-12, mocked_atsim.get_energy_spread()
    )


def test_get_energy_loss(mocked_atsim, at_lattice):
    numpy.testing.assert_almost_equal(
        1.7599102965879e-29, mocked_atsim.get_energy_loss()
    )


def test_get_damping_partition_numbers(mocked_atsim, at_lattice):
    numpy.testing.assert_almost_equal(
        numpy.array([-1, 1, 4]), mocked_atsim.get_damping_partition_numbers()
    )


def test_get_damping_times(mocked_atsim, at_lattice):
    E0 = 5
    U0 = mocked_atsim.get_energy_loss()
    T0 = 0.1 * (len(at_lattice) + 1) / speed_of_light
    damping_partition_numbers = mocked_atsim.get_damping_partition_numbers()
    damping_times = (2 * T0 * E0) / (U0 * damping_partition_numbers)
    numpy.testing.assert_almost_equal(damping_times, mocked_atsim.get_damping_times())


def test_get_linear_dispersion_action(mocked_atsim):
    assert mocked_atsim.get_linear_dispersion_action() == 2.5


def test_get_horizontal_emittance(mocked_atsim):
    eps_x = -(62.5 * at.constants.Cq) / at.constants.e_mass**2
    numpy.testing.assert_almost_equal(eps_x, mocked_atsim.get_horizontal_emittance())
