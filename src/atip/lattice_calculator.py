import asyncio
import logging
import multiprocessing
import pickle
from concurrent.futures import ProcessPoolExecutor
from dataclasses import dataclass
from enum import StrEnum, auto
from functools import partial

import numpy
from numpy.typing import ArrayLike

DP_CHROM_STEP = 1e-6


@dataclass
class LatticeData:
    twiss: ArrayLike
    tunes: ArrayLike
    chrom: ArrayLike
    emittance: ArrayLike
    radint: ArrayLike


class LinoptType(StrEnum):
    LINOPT2 = auto()
    LINOPT4 = auto()
    LINOPT6 = auto()


@dataclass(frozen=True)
class SimParams:
    linopt: LinoptType = LinoptType.LINOPT6
    emittance: bool = True
    chromaticity: bool = True
    radiation: bool = True

    def __post_init__(self):
        """Check that we have a valid combination of simulation parameters."""
        try:
            LinoptType(self.linopt)
        except ValueError as e:
            raise ValueError(
                f"{self.linopt} is not a valid linopt function. Choose from: "
                f"{[sp.value for sp in LinoptType]}"
            ) from e

        if self.linopt == LinoptType.LINOPT2 or self.linopt == LinoptType.LINOPT4:
            if self.emittance or self.radiation:
                raise ValueError(
                    "Emittance and radiation calculations must be disabled when using "
                    f"{self.linopt}",
                )
        elif self.linopt == LinoptType.LINOPT6:
            if not self.radiation and self.emittance:
                raise ValueError(
                    "You cannot calculate emittance with radiation disabled",
                )


def _init_worker(log_level: int, formatter: logging.Formatter | None):
    """Configure logging in a worker process.

    Workers started with the spawn or forkserver methods do not inherit the parent
    process's logging configuration, so it must be set up again in each worker. The
    parent's formatter is used, with its output prefixed by the process name.

    Args:
        log_level (int): The logging level to use in the worker process.
        formatter (logging.Formatter | None): The parent process's root logger
            formatter.
    """
    if formatter is None:
        formatter = logging.Formatter(logging.BASIC_FORMAT)

    handler = logging.StreamHandler()
    handler.setFormatter(
        logging.Formatter("%(processName)s " + formatter._fmt, formatter.datefmt)  # noqa: SLF001
    )
    logger = logging.getLogger()
    logger.setLevel(log_level)
    logger.addHandler(handler)


def find_orbit_helper(
    linopt_mode,
    at_lattice_pickle,
    refpts,
    last_orbit,
):
    """Calculate the orbit and linear optics for the supplied lattice."""
    at_lattice = pickle.loads(at_lattice_pickle)
    match linopt_mode:
        case LinoptType.LINOPT2:
            orbit_func = at_lattice.find_orbit
        case LinoptType.LINOPT4:
            orbit_func = at_lattice.find_orbit4
        case LinoptType.LINOPT6:
            orbit_func = at_lattice.find_orbit6

    orbit0, _ = orbit_func(refpts=refpts, guess=last_orbit)
    logging.debug("Completed orbit calculation.")

    return orbit0


def linopt_helper(
    linopt_mode,
    at_lattice_pickle,
    refpts,
    orbit0,
):
    """Calculate the orbit and linear optics for the supplied lattice."""
    at_lattice = pickle.loads(at_lattice_pickle)
    match linopt_mode:
        case LinoptType.LINOPT2:
            linopt_func = at_lattice.linopt2
        case LinoptType.LINOPT4:
            linopt_func = at_lattice.linopt4
        case LinoptType.LINOPT6:
            linopt_func = at_lattice.linopt6

    # Because this may be run on a different process to the one which calculated
    # the orbit, we use keep_lattice=False to eliminate potential issues.
    _, beamdata, twiss = linopt_func(
        refpts=refpts,
        orbit=orbit0,
        get_chrom=False,
        keep_lattice=False,
    )
    logging.debug("Completed linear optics calculation.")

    full_twiss = numpy.zeros(len(refpts), dtype=twiss.dtype)
    full_twiss[refpts] = twiss
    return beamdata, full_twiss


def rad_helper(calc_rad, at_lattice_pickle, full_twiss):
    """Calculate radiation integrals for the supplied lattice."""
    at_lattice = pickle.loads(at_lattice_pickle)
    if calc_rad:
        radint = at_lattice.get_radiation_integrals(twiss=full_twiss)
        logging.debug("Completed radiation calculation.")
    else:
        radint = ()
    return radint


def chrom_helper(calc_chrom, at_lattice_pickle):
    """Calculate chromaticity for the supplied lattice."""
    at_lattice = pickle.loads(at_lattice_pickle)
    if calc_chrom:
        at_lattice.disable_6d(copy=False)
        tunes_0 = at_lattice.get_tune(dp=0.0)
        tunes_dp = at_lattice.get_tune(dp=DP_CHROM_STEP)
        chrom = (tunes_0 - tunes_dp) / DP_CHROM_STEP
        chrom = numpy.append(chrom, 0.0)
        logging.debug("Completed chromaticity calculation.")
    else:
        chrom = ()
    return chrom


def emit_helper(calc_emit, at_lattice_pickle, orbit0):
    """Calculate emittance data for the supplied lattice and solved orbit."""
    at_lattice = pickle.loads(at_lattice_pickle)
    if calc_emit:
        # Because this may be run on a different process to the one which calculated
        # the orbit, we use keep_lattice=False to eliminate potential issues.
        emit_data = at_lattice.ohmi_envelope(orbit=orbit0, keep_lattice=False)
        logging.debug("Completed emittance calculation.")
    else:
        emit_data = ()
    return emit_data


class Calculator:
    def __init__(self, at_lattice):
        self._orbit = None
        self._loop = asyncio.get_running_loop()
        self._executor = ProcessPoolExecutor(
            max_workers=5,
            mp_context=multiprocessing.get_context("spawn"),
            initializer=_init_worker,
            initargs=(
                logging.getLogger().getEffectiveLevel(),
                next((h.formatter for h in logging.getLogger().handlers), None),
            ),
        )

        self._rp = numpy.zeros(len(at_lattice) + 1, dtype=bool)
        for i, element in enumerate(at_lattice):
            if element.FamName == "BPM" or element.Class == "Dipole":
                self._rp[i] = 1

    async def run_lattice_calculations(self, at_lattice, sp):
        """Perform the physics calculations on the lattice.

        .. Note:: Each part of the calculation which takes a significant amount
        of time is executed in a new process which is awaited to allow other
        cothreads to run. Where possible, multiple calculations are executed in
        parallel across different processes.

        .. Note:: We pickle the lattice once at the start. This means that we dont
        have to pickle it each time we start a new process and it wont be overwritten
        by any concurrent lattice changes.

        Args:
            at_lattice (at.lattice_object.Lattice): AT lattice definition.
        """

        at_lattice_pickle = pickle.dumps(at_lattice, protocol=pickle.HIGHEST_PROTOCOL)

        logging.debug("Starting physics calculations.")
        logging.debug(
            f"Using simulation params: {sp.linopt}, emittance={sp.emittance}, "
            f"chromaticity={sp.chromaticity}, radiation={sp.radiation}"
        )

        find_orbit_task = self._loop.run_in_executor(
            self._executor,
            partial(
                find_orbit_helper,
                sp.linopt,
                at_lattice_pickle,
                self._rp,
                self._orbit,
            ),
        )

        chrom_task = self._loop.run_in_executor(
            self._executor,
            partial(
                chrom_helper,
                sp.chromaticity,
                at_lattice_pickle,
            ),
        )

        orbit0 = await find_orbit_task

        linopt_task = self._loop.run_in_executor(
            self._executor,
            partial(
                linopt_helper,
                sp.linopt,
                at_lattice_pickle,
                self._rp,
                orbit0,
            ),
        )

        emittance_task = self._loop.run_in_executor(
            self._executor,
            partial(
                emit_helper,
                sp.emittance,
                at_lattice_pickle,
                orbit0,
            ),
        )

        beamdata, twiss = await linopt_task

        rad_task = self._loop.run_in_executor(
            self._executor,
            partial(
                rad_helper,
                sp.radiation,
                at_lattice_pickle,
                twiss,
            ),
        )

        # Wait for emittance, radiation and chromaticity calculations
        emitdata, radint, chrom = await asyncio.gather(
            emittance_task, rad_task, chrom_task
        )
        logging.debug("All calculations complete.")

        beamdata["chromaticity"] = chrom
        self._orbit = orbit0
        return LatticeData(
            twiss, beamdata.tune, beamdata.chromaticity, emitdata, radint
        )
