import asyncio
import os
import random

import at
import pytac

import atip


def load_at_lattice(mode="I04", **kwargs):
    """Load an AT lattice from a .mat file in the 'rings' directory.

    .. Note:: I add custom attributes 'Index' and 'Class' to each of the
       elements in the AT lattice as I find them useful for debugging.

    Args:
        mode (str): The lattice operation mode.
        kwargs: any keyword arguments are passed to the AT lattice creator.

    Returns:
        at.lattice.Lattice: An AT lattice object.
    """
    filepath = os.path.join(
        os.path.dirname(__file__), "".join(["rings/", mode, ".mat"])
    )
    at_lattice = at.load.load_mat(filepath, name=mode, **kwargs)
    for index, elem in enumerate(at_lattice):
        elem.Index = index + 1
        elem.Class = elem.__class__.__name__
    return at_lattice


async def loader(
    mode="I04",
    sim_params=None,
    callback=None,
):
    """Load a unified lattice of the specifed mode.

    .. Note:: A unified lattice is a Pytac lattice where the corresponding AT
       lattice has been loaded into the Pytac lattice's simulator data source
       by means of ATIP.

    Args:
        mode (str): The lattice operation mode.
        sim_params (SimParams | None): An optional dataclass containing the pyAT
            simulation parameters to use.
        callback (typing.Callable): Callable to be called after completion of each
                              round of physics calculations in ATSimulator.

    Returns:
        pytac.lattice.Lattice: A Pytac lattice object with the simulator data
                                source loaded.
    """
    pytac_lattice = pytac.load_csv.load(mode, symmetry=24)
    at_lattice = load_at_lattice(
        mode,
        periodicity=1,
        energy=await pytac_lattice.get_value("energy", units=pytac.PHYS),
    )
    lattice = await atip.load_sim.load(
        pytac_lattice,
        at_lattice,
        sim_params,
        callback,
    )
    return lattice


def preload_at(at_lat):
    """Load the elements onto an 'elems' object's attributes by type so that
    groups of elements of the same type (class) can be more easily accessed,
    e.g. 'elems.dipole' will return a list of all the dipoles in the lattice.
    As a special case 'elems.all' will return all the elements in the lattice.

    Args:
        at_lat (at.lattice.Lattice): The AT lattice object from which to get
                                      the elements.

    returns:
        obj (class): The elems object with the elements loaded onto it by type.
    """

    class elems:
        pass

    elems.all = [elem for elem in at_lat]  # noqa: C416
    elems_dict = {
        type_: []
        for type_ in [
            "ThinMultipole",
            "Quadrupole",
            "M66",
            "Octupole",
            "Sextupole",
            "Corrector",
            "LongElement",
            "Element",
            "RFCavity",
            "Monitor",
            "Bend",
            "Marker",
            "Drift",
            "Multipole",
            "Aperture",
            "Dipole",
        ]
    }
    for elem in at_lat:
        elems_dict[type(elem).__name__].append(elem)
    for elem_type, elements in elems_dict.items():
        if len(elements) > 0:
            setattr(elems, elem_type, elements)
    return elems


def preload(pytac_lat):
    """Load the elements onto an 'elems' object's attributes by family so that
    groups of elements of the same family can be more easily accessed, e.g.
    'elems.bpm' will return a list of all the BPMs in the lattice. As a
    special case 'elems.all' will return all the elements in the lattice.

    Args:
        pytac_lat (pytac.lattice.Lattice): The Pytac lattice object from which
                                            to get the elements.

    returns:
        obj(class): The elems object with the elements loaded onto it by family.
    """

    class elems:
        pass

    elems.all = pytac_lat.get_elements()
    for family in pytac_lat.get_all_families():
        setattr(elems, family, pytac_lat.get_elements(family))
    return elems


def get_atsim(target):
    """Get the ATSimulator object being used by a unified Pytac lattice.

    Args:
        target (pytac.lattice.Lattice or ATSimulator): An ATSimulator object
                                                        or a Pytac lattice
                                                        from which an
                                                        ATSimulator object can
                                                        be extracted.

    Returns:
        ATSimulator: The simulator object performing the physics calculations.
    """
    if isinstance(target, atip.simulator.ATSimulator):
        return target
    else:  # Pytac lattice
        return target._data_source_manager._data_sources[pytac.SIM]._atsim  # noqa: SLF001


def get_sim_lattice(target):
    """Get the AT lattice that the simulator is using.

    Args:
        target (pytac.lattice.Lattice or ATSimulator): An ATSimulator object
                                                        or a Pytac lattice
                                                        from which an
                                                        ATSimulator object can
                                                        be extracted.

    Returns:
        at.lattice.Lattice: The corresponding AT lattice used by the simulator.
    """
    return get_atsim(target).get_at_lattice()


async def toggle_thread(target):
    """Pause or unpause the ATSimulator calculation thread.

    Args:
        target (pytac.lattice.Lattice or ATSimulator): An ATSimulator object
                                                        or a Pytac lattice
                                                        from which an
                                                        ATSimulator object can
                                                        be extracted.
    """
    await get_atsim(target).toggle_calculations()


async def trigger_calc(target):
    """Manually trigger a recalculation of the physics data on the ATSimulator
    object of the given unified Pytac lattice.

    Args:
        target (pytac.lattice.Lattice or ATSimulator): An ATSimulator object
                                                        or a Pytac lattice
                                                        from which an
                                                        ATSimulator object can
                                                        be extracted.
    """
    atsim = get_atsim(target)
    await atsim.trigger_calculation()
    print("Recalculation manually triggered.")


async def test_atip() -> bool:
    """Perform a series of lattice sets and print the results to stdout to demonstrate
    that atip is functional.

    Returns: True if test completes."""
    print("Starting atip test.")

    # Load the DIAD lattice from Pytac.
    lat = pytac.load_csv.load("DIAD")
    await atip.load_sim.load_from_filepath(lat, "../atip/src/atip/rings/DIAD.mat")
    # Use the sim by default.
    lat.set_default_data_source(pytac.SIM)
    # The initial beam position is zero.
    print(await lat.get_value("x"))

    # Get the first horizontal corrector magnet and set its current to 1A.
    hcor1 = lat.get_elements("HSTR")[0]
    for _ in range(5):
        kick: float = random.uniform(0, 2)
        print(f"Applying x_kick of {kick}")
        await hcor1.set_value("x_kick", kick, units=pytac.ENG)
        # Now the x beam position has changed.
        print(f"New data: {await lat.get_value('x')}")
        await asyncio.sleep(1)

    print("Test completed successfully.")
    return True
