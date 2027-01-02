"""What a recorded change means beyond its row, said once.

Every process that writes to the board subscribes the same three: the agent
sessions a change bears on, the boards watching it, and the hooks waiting for
it. The app and the voice worker both do, because a card moved by voice has to
do everything a card moved by hand does.

The trail imports none of these, which is what lets each of them import it.
"""

from __future__ import annotations

from app.realtime import doorbell
from app.services import activity, agent_sessions, hooks


def subscribe_all() -> None:
    """Subscribe them to the trail. Safe to call again."""
    activity.subscribe(agent_sessions.on_recorded)
    activity.subscribe(doorbell.ring)
    activity.subscribe(hooks.on_recorded)
