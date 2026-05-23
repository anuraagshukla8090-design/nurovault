"""
NeuronVault — Generic State Machine Base
==========================================
Type-safe finite state machine for domain entity lifecycle management.

Design:
- Generic over State (StrEnum) and Trigger (StrEnum) so each machine is
  fully typed with no casting.
- Transition table defined declaratively — the machine enforces it uniformly.
- Guards: optional callables that can veto a transition at runtime.
- Side effects (callbacks) are registered per transition for clean hooks.
- InvalidTaskTransitionError is raised on illegal transitions, never silently
  ignored.

Usage:
    class MyState(StrEnum): A = "a"; B = "b"
    class MyTrigger(StrEnum): GO = "go"

    machine = StateMachine(
        initial=MyState.A,
        transitions={
            (MyState.A, MyTrigger.GO): MyState.B,
        }
    )
    machine.trigger(MyTrigger.GO)  # → MyState.B
"""

from __future__ import annotations

from collections.abc import Callable, Awaitable
from typing import Generic, TypeVar

from neuronvault.core.exceptions import InvalidTaskTransitionError

S = TypeVar("S")   # State type (StrEnum)
T = TypeVar("T")   # Trigger type (StrEnum)

# Transition key: (current_state, trigger) → next_state
TransitionTable = dict[tuple[S, T], S]  # type: ignore[type-var]

# Guard: returns True to allow transition, False to block
GuardFn = Callable[[], bool]

# Sync or async side-effect called after a successful transition
OnTransitionFn = Callable[[S, T, S], Awaitable[None] | None]


class StateMachine(Generic[S, T]):
    """Generic FSM for domain entity lifecycle."""

    def __init__(
        self,
        *,
        initial: S,
        transitions: TransitionTable,
        guards: dict[tuple[S, T], GuardFn] | None = None,
        on_transition: list[OnTransitionFn] | None = None,
    ) -> None:
        self._state: S = initial
        self._transitions = transitions
        self._guards: dict[tuple[S, T], GuardFn] = guards or {}
        self._on_transition: list[OnTransitionFn] = on_transition or []

    @property
    def state(self) -> S:
        return self._state

    def can_trigger(self, trigger: T) -> bool:
        """Return True if the trigger is valid from the current state."""
        return (self._state, trigger) in self._transitions

    def trigger(self, trigger: T) -> S:
        """Execute a synchronous state transition.

        Raises InvalidTaskTransitionError if the transition is not allowed or
        a guard vetoes it.
        """
        key = (self._state, trigger)
        if key not in self._transitions:
            raise InvalidTaskTransitionError(
                f"Trigger {trigger!r} is not valid from state {self._state!r}",
                details={"current_state": str(self._state), "trigger": str(trigger)},
            )
        guard = self._guards.get(key)
        if guard and not guard():
            raise InvalidTaskTransitionError(
                f"Guard blocked transition {self._state!r} → trigger={trigger!r}",
                details={"current_state": str(self._state), "trigger": str(trigger)},
            )
        previous = self._state
        self._state = self._transitions[key]

        # Fire synchronous side-effects (async ones must be called via atrigger)
        for cb in self._on_transition:
            result = cb(previous, trigger, self._state)
            if hasattr(result, "__await__"):
                # Warn: async callback called in sync context — schedule separately
                import warnings
                warnings.warn(
                    f"Async on_transition callback ignored in sync trigger. "
                    f"Use `await machine.atrigger(...)` instead.",
                    stacklevel=2,
                )
        return self._state

    async def atrigger(self, trigger: T) -> S:
        """Execute an async-aware state transition (awaits async callbacks)."""
        import asyncio

        key = (self._state, trigger)
        if key not in self._transitions:
            raise InvalidTaskTransitionError(
                f"Trigger {trigger!r} is not valid from state {self._state!r}",
                details={"current_state": str(self._state), "trigger": str(trigger)},
            )
        guard = self._guards.get(key)
        if guard and not guard():
            raise InvalidTaskTransitionError(
                f"Guard blocked transition {self._state!r} → trigger={trigger!r}",
                details={"current_state": str(self._state), "trigger": str(trigger)},
            )
        previous = self._state
        self._state = self._transitions[key]

        for cb in self._on_transition:
            result = cb(previous, trigger, self._state)
            if asyncio.iscoroutine(result):
                await result

        return self._state

    def allowed_triggers(self) -> list[T]:
        """Return all valid triggers from the current state."""
        return [t for (s, t) in self._transitions if s == self._state]

    def __repr__(self) -> str:
        return f"StateMachine(state={self._state!r})"
