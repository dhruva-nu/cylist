"""What board voice knows and says, with no model and no call in sight.

:mod:`.hearing` works out which card or goal somebody named; :mod:`.facts` reads
what is asked about, as the person asking; :mod:`.turn` has those reads ready by
the time a model asks for them; :mod:`.answers` words them, and says what each
answer is *of*; :mod:`.pacing` points at each of those as it is spoken about;
:mod:`.prompt` is what the model is told. The brain that puts them together is
:mod:`app.voice.voqalize.board`.
"""
