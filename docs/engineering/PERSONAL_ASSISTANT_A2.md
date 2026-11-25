# A2 — A retry belongs to the same visible turn

A timeout or lost response leaves the president unsure whether the prompt
went through. The browser keeps one pending prompt and retries its UUID
with the same content. Core validates and echoes the UUID after authorization
and successful generation. The browser moves the pending turn into the
transcript only when the echo matches. It blocks another send while that
request is in flight.

A2 generation is stateless and has no business effects, so a user retry
can run it again. Storing a response cache in this slice would introduce
conversation retention before A3. The browser makes retries explicit and
distinguishes timeouts from unavailability. The Go boundary still receives
one bounded request per attempt.
