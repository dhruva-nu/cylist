"""Voice, on the server's side: who is in a session, and what is waiting for a yes.

:mod:`.gateway` asks Voqalize for a session, :mod:`.sessions` keeps whose it is
and whether it is still running, and :mod:`.proposals` holds the one change
that has been read back. The talking itself is the voice worker's, in
:mod:`app.voice`, which calls the last two exactly as the routes do.
"""
