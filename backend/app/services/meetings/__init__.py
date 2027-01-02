"""Meetings: listening to a room, and keeping the board up to date from it.

Split by what is being done:

* :mod:`.meetings` starts, pauses, resumes, ends and deletes one, keeps its
  clock, and holds the lock everything else here is done under;
* :mod:`.lines` is what was said;
* :mod:`.changes` is what was done about it: applying a block of writes to a
  card, undoing it, putting it back. :mod:`.parts` is what such a block is
  stored as, :mod:`.writing` how each part of one reaches a card and leaves it
  again, and :mod:`.since` finds out who got there afterwards;
* :mod:`.questions` is what Cylist would not do without asking;
* :mod:`.hearing` is the interface for whatever reads the lines. It is the only
  way in for something that was heard, and what makes repeating it safe;
* :mod:`.voice` is what starting and stopping needs from the voice services.

Nothing here decides what somebody meant. What it does decide is that every
write is one the acting person could have made by hand at that moment, that it
is made once, and that it can be taken back.

**One order for the locks**, everywhere in this package: the project, the
meeting, then the card. Creating a card locks its project to number it, and an
activity entry refers to the project, so a transaction that held a meeting while
waiting for its project could be waiting on one that wants the meeting.
"""
