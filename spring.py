"""Spring animation maths. No Qt.

A damped spring that can be retargeted at any moment: it keeps its current
value and velocity, so a new target continues smoothly with no jumps.
"""
import math

# Quick with a slight overshoot (damping ratio ~0.72).
DEFAULT_STIFFNESS = 420.0
DEFAULT_DAMPING = 2 * math.sqrt(DEFAULT_STIFFNESS) * 0.72
STEP = 1 / 240  # fixed sub-step for stable integration


class Spring:
    __slots__ = ("value", "velocity", "target", "stiffness", "damping", "rest_eps")

    def __init__(self, value=0.0, stiffness=DEFAULT_STIFFNESS, damping=DEFAULT_DAMPING, rest_eps=0.05):
        self.value = float(value)
        self.velocity = 0.0
        self.target = float(value)
        self.stiffness = stiffness
        self.damping = damping
        self.rest_eps = rest_eps

    def set_target(self, target):
        self.target = float(target)

    def snap(self, value=None):
        """Jump straight to a value (used when animations are turned off)."""
        if value is not None:
            self.target = float(value)
        self.value = self.target
        self.velocity = 0.0

    def step(self, dt):
        if self.at_rest():
            self.value, self.velocity = self.target, 0.0
            return
        dt = max(0.0, min(dt, 0.1))  # a long stall must not explode the spring
        while dt > 1e-9:
            h = min(STEP, dt)
            force = -self.stiffness * (self.value - self.target) - self.damping * self.velocity
            self.velocity += force * h  # semi-implicit Euler
            self.value += self.velocity * h
            dt -= h

    def at_rest(self):
        return abs(self.value - self.target) < self.rest_eps and abs(self.velocity) < self.rest_eps * 10


class SpringGroup:
    """Several named springs driven together (width, height, radius...)."""

    def __init__(self, **values):
        self.springs = {k: Spring(v) for k, v in values.items()}

    def __getitem__(self, key):
        return self.springs[key].value

    def set_targets(self, **targets):
        for k, v in targets.items():
            self.springs[k].set_target(v)

    def snap(self, **targets):
        for k, v in targets.items():
            self.springs[k].snap(v)

    def step(self, dt):
        for s in self.springs.values():
            s.step(dt)

    def at_rest(self):
        return all(s.at_rest() for s in self.springs.values())


class Fade:
    """Linear fade from the current value toward a target over a duration."""

    __slots__ = ("value", "target", "speed")

    def __init__(self, value=1.0):
        self.value = float(value)
        self.target = float(value)
        self.speed = 1.0

    def to(self, target, duration):
        self.target = float(target)
        self.speed = abs(self.target - self.value) / duration if duration > 0 else float("inf")
        if self.speed == float("inf"):
            self.value = self.target

    def step(self, dt):
        if self.value < self.target:
            self.value = min(self.target, self.value + self.speed * dt)
        elif self.value > self.target:
            self.value = max(self.target, self.value - self.speed * dt)

    def at_rest(self):
        return self.value == self.target
