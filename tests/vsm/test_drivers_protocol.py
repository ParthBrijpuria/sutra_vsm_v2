from sutra.core.events import EVENT_TYPES
from sutra.core.protocols import RoleDriver
from sutra.vsm.drivers import default_drivers


def test_every_driver_is_a_role_driver_with_known_triggers():
    drivers = default_drivers()
    assert len({type(d) for d in drivers}) == len(drivers)
    for d in drivers:
        assert isinstance(d, RoleDriver)
        assert d.triggers() and set(d.triggers()) <= set(EVENT_TYPES), type(d).__name__
