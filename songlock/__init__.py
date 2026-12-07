"""SongLock — lock generated singer video to a finished song master, block by block.

The song master is the clock. The long waveform is split into sung blocks;
one video clip is generated per block against that block's audio span;
every clip is verified by ASR word-timing diff against its master span;
assembly lays the verified clips on the master timeline with the master as
the only audio track, so drift can never accumulate.
"""

__version__ = "0.1.0"
