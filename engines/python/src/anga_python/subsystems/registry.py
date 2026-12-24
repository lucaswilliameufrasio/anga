"""Registered society subsystems.

Adding a subsystem means adding exactly one line here (keep it sorted): the
module ``anga_python.subsystems.<name>`` must expose ``SUBSYSTEM``. The Rust
engine has the matching line in ``engines/rust/src/subsystems/mod.rs``.
"""

NAMES = (
    "civics",
    "culture",
    "disasters",
    "education",
    "education",
    "family",
    "health",
    "reputation",
    "residency",
)
