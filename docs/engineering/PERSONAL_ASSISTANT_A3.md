# A3 — Save a private conversation

Reopening Ask Campusly should restore the president's turns. Browser
storage would tie the chat to one device and make authoritative deletion
difficult. Core stores the conversation in PostgreSQL under the same
organization and student that passed the live presidency check. A
conversation survives until the owner deletes it. Deletion removes the
conversation and cascades to its turns. There is no search copy,
backup/export integration or expiry job in the synthetic lab.

The first version restores or creates one conversation and shows its history.
Core saves one prompt and one complete answer as a turn. It releases the
database transaction before Go inference. On return it locks the owner
scope and conversation, checks the turn ID again and saves only against
the history it read. A second request with the same ID and text gets the
saved answer. A different prompt reusing that ID is a conflict. Deleting
a conversation while generation is running prevents a late answer from
recreating it. The conversation holds up to 100 turns. At most the two
latest turns go to Go as context.

Verify a reload, deletion and an attempt by another authorized president
to read the same ID. Check a mismatched retry payload, concurrent sends,
and role loss before saving. Roll back to A2 by stopping the local services
and downgrading the assistant migration in the disposable database.
