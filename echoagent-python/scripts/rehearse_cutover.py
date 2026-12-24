"""Offline gate simulation. No database, network, routing or credentials."""

from dataclasses import dataclass, replace
from typing import Literal


@dataclass(frozen=True)
class Cohort:
    writer: Literal["java", "python"]
    active: int = 0
    uncertain: int = 0
    data_verified: bool = False
    frozen: bool = False

    def transfer(self, target):
        if target == self.writer:
            return self
        if (
            target not in {"java", "python"}
            or not self.frozen
            or self.active
            or self.uncertain
            or not self.data_verified
        ):
            raise ValueError("Reconcile operations and verify data before transfer")
        return Cohort(target)


def rehearse():
    old = Cohort("java", active=1)
    for unsafe in (
        old,
        replace(old, active=0, frozen=True),
        Cohort("java", uncertain=1, frozen=True, data_verified=True),
    ):
        try:
            unsafe.transfer("python")
        except ValueError:
            continue
        raise AssertionError("unsafe promotion")
    new = Cohort("java", frozen=True, data_verified=True).transfer("python")
    assert new.writer == "python"
    interrupted = replace(new, frozen=True, uncertain=1)
    try:
        interrupted.transfer("java")
    except ValueError:
        pass
    else:
        raise AssertionError("unsafe rollback")
    restored = replace(interrupted, uncertain=0, data_verified=True).transfer("java")
    assert restored.writer == "java"
    print("Offline promotion and rollback gate checks passed. No traffic changed.")


if __name__ == "__main__":
    rehearse()
