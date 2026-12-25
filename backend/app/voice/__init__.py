"""The voice worker: the end of a call that thinks.

A process of its own, ``python -m app.voice.worker``, from the same image as
the app. It dials out to Voqalize's relay and is handed every call made to this
deployment's agent. It reads and writes through :mod:`app.services`, as the
person who started the call, and never over HTTP to ourselves.

:mod:`.calls` is what a brain works with: whose call this is, and a
transaction to act in as them. :mod:`.worker` is the process round it.

**Only** :mod:`app.voice.voqalize` **imports the Voqalize SDK** (and :mod:`.worker`,
which starts it), so that
everything a brain decides can be tested, and read, without one.
"""
