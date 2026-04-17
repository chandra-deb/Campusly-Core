---
layout: post
title: "Volunteer QR Security Explained for Non-Technical Readers"
date: 2026-04-07
categories: [product, security, attendance]
tags: [qr, volunteer, attendance, beginner]
summary: "A plain-language explanation of how rotating volunteer QR attendance works, why we use it, and how frontend and backend solve the problem together."
draft: false
---

# Volunteer QR Security Explained for Non-Technical Readers

## Who This Is For

This version is for people who are not deeply technical.
No advanced coding knowledge is needed.

---

## 1) What We Want

We want a student attendance system where:

1. Students can mark attendance quickly.
2. Screenshots and old QR images should not work.
3. Organizers can trust attendance records.
4. The process still feels simple in real events.

---

## 2) Why We Need This

A normal static QR has one big problem:

1. Someone can capture it and share it.
2. Others can use it later, even if they were not physically present.

So the core problem is:

How do we keep scanning easy, but make copied QR useless quickly?

---

## 3) How We Solve It (Big Idea)

We use a rotating QR token.

1. Each volunteer gets a private secret at shift start.
2. Frontend (volunteer phone) creates a new token every 5 seconds.
3. Student scans and sends token data to backend.
4. Backend recomputes what the token should be.
5. If both sides match, attendance is accepted.
6. If not, attendance is rejected.

In short:

Frontend generates fast. Backend verifies strictly.

---

## 4) How Frontend Does Its Part

The volunteer app receives:

1. secret key
2. volunteer id
3. window id
4. server time (optional helper)

Then it keeps generating a new token for each time bucket.

```pseudocode
EVERY 5 SECONDS:
  unix_time = current_device_time_in_seconds()
  interval = floor(unix_time / 5)

  payload = volunteer_id + ":" + window_id + ":" + interval
  full_hash = HMAC_SHA256(secret_key, payload)
  token = first_16_characters(full_hash)

  show_qr(type="volunteer", window_id, volunteer_id, token)
```

If device clock might be off, frontend can align with server time.

```pseudocode
when_shift_starts:
  offset = server_time - device_time_at_start

during_generation:
  adjusted_unix_time = current_device_time + offset
  interval = floor(adjusted_unix_time / 5)
```

---

## 5) How Student App Helps

Student app is simple:

1. Scan volunteer QR.
2. Read token and related fields.
3. Send them to backend.

```pseudocode
on_scan_qr:
  send_to_backend(
    type = "volunteer",
    window_id = scanned_window_id,
    volunteer_id = scanned_volunteer_id,
    token = scanned_token
  )
```

---

## 6) How Backend Verifies Trust

Backend does not trust the received token blindly.
It recomputes expected tokens from stored secret.

```pseudocode
on_mark_attendance_request(data):
  current_interval = floor(current_server_unix_time / 5)

  expected_current = make_token(secret, volunteer_id, window_id, current_interval)
  expected_previous = make_token(secret, volunteer_id, window_id, current_interval - 1)

  if data.token == expected_current or data.token == expected_previous:
    continue_business_checks()
    save_attendance()
  else:
    reject("invalid or expired token")
```

Why check two intervals?

1. Current interval: normal valid token.
2. Previous interval: small grace for real-world delays.

This is why people say about 10 seconds of validity:

1. 5 seconds current bucket
2. 5 seconds previous bucket

---

## 7) Why This Works Well

1. Fast for users: scanning is still easy.
2. Safer than static QR: copied screenshots expire quickly.
3. Reliable: backend recomputes and verifies, not blind trust.
4. Practical: small grace handles slow phones and network delay.
5. Auditable: backend stores who verified and when.

---

## 8) One-Sentence Summary

We solve attendance fraud by using short-lived rotating QR tokens that frontend generates from a secret and backend independently recomputes and verifies before recording attendance.

---

## 9) Non-Technical Analogy

Imagine a door password that changes every 5 seconds.

1. Guard knows a private rule to create the password.
2. Visitor reads the current password and submits it.
3. Security desk calculates the expected password again.
4. If both match, entry is allowed.

That is exactly what this system does digitally.
