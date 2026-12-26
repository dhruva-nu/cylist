"""Reading a meeting: what each thing said leads to, with no call and no model in sight.

:mod:`.listener` writes down every line and has each read in turn. :mod:`.reading`
is what a model is shown and what it may answer. It only ever proposes:
:mod:`.deciding` makes of that what the board will be asked for, and it is plain
code, with :mod:`.people`, :mod:`.dates` and :mod:`.cards` working out who, when and
which. So nothing a model says, and nothing somebody says to a model, can name a
person who was not named, a card that was not meant, or an act that is not here.
"""
