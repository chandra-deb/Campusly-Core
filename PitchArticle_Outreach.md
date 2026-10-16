# A Better System for Student Activities, from Registration to Proof of Participation

I built an activity management app that streamlines everything from activity registration to stamps. This article shows how it works.

TL;DR for busy presidents:
- Students: find activity, join in 2 taps, scan QR in the room, show proof for stamps.
- Organizers: publish once, check attendance with QR or volunteers, filter by attendance for stamps.
- Pilot: one activity, 5-min setup, we stand with you on day one.

To understand it, look at it from two sides: first the Student side, then the Organizer / President side.

---

## 1. Student POV: Join in Seconds, Prove You Were There

Students sign up with their university email (like 2023xxxxxxxx@nuist.edu.cn) and log in.

On the homepage, they see recently published activities from different departments. They tap any activity to see details — dates, venue, seats left, registration deadline — and join in two taps if registration is still open.

> [SCREENSHOT PLACEHOLDER S1: Student - Home / Discover with recent activities]

If plans change, they can withdraw themselves so the spot goes to the next student. If the activity is full, they join the waitlist. For selective activities, they fill in a short application form and wait for a reviewer (president / trainer) to accept or reject them. They can also check who else is joining — who is registered and who is waitlisted.

> [SCREENSHOT PLACEHOLDER S2: Student - Activity detail with Register / Join Waitlist / Withdraw + Who is joining]

On event day, the organizer shows a QR code, students scan it with their phone to mark attendance.

Later, students open the Progress tab. It lists all activities they participated in. Tapping one shows detailed participation info — how many sessions they attended. They use this as proof to claim the physical activity stamp from the department.

> [SCREENSHOT PLACEHOLDER S3: Student - Scan QR + Progress / Proof detail]

That's it for students: discover, join, scan, prove.

---

## 2. Organizer / President POV: Set It Up Once, Let the App Handle the Rest

Organizers create the activity in the app. While creating, they configure:

- how many seats are available
- waitlist on or off
- priority for particular departments
- application form + reviewers, if selection is needed

> [SCREENSHOT PLACEHOLDER P1: President - Create activity with seats, waitlist, department priority, application form]

Once created, the app opens the sessions page. Sessions are the event days — one activity can span multiple days/sessions.

New activities start as Draft. Once sessions are added, the organizer publishes the activity. Students can then register based on the registration start / end time.

> [SCREENSHOT PLACEHOLDER P2: President - Sessions list + Publish]

On the session day, the organizer opens that session's detail page and creates attendance windows. There are two types:

**1. Standard QR:** show the attendance QR on your own machine (computer / mobile) and let students scan it. Best for small rooms.

**2. Volunteer QR:** for big, crowded halls where one screen doesn't work.

> [SCREENSHOT PLACEHOLDER P3: President - Session detail with Create attendance window: Standard vs Volunteer]

For volunteer checking, add volunteers to that session beforehand — different sessions can have different volunteers. Volunteers are also students in the app.

Once a volunteer window is live, assigned volunteers go to the "Me" tab and tap to show the volunteer QR on their own phones. They walk to the students and hold it up, students scan on the spot. The volunteer QR rotates every few seconds and only works while that volunteer is on shift. Every scan is logged with who checked whom and when.

> [SCREENSHOT PLACEHOLDER P4: Volunteer flow collage - Me tab volunteer QR + President scan stats]

After the activity, the organizer filters students by attendance — for example, attended at least 3 of 4 sessions — and stamps physical cards in minutes. Or they can just ask the student to show their in-app proof. Either way works.

> [SCREENSHOT PLACEHOLDER P5: President - Filter by attended sessions for stamp list]

### When attendance alone isn't enough — exams and competitions included

Most activities end at stamps. Some need scores too. Same flow covers that — no extra app, no manual matching.

**If your activity ends with an exam — just upload the scores:** Some activities, like in IMSA and CESS, include a short exam. Students can take it on any platform as long as results export to a .csv with `score` and `student_id` columns. The organizer uploads that file to CAMS, sets minimum session attendance + minimum passing score, and the system cross-checks: was the taker registered, did they attend enough sessions, did they pass? Then it returns a clean, cross-checked csv to download.

> [SCREENSHOT PLACEHOLDER P6: President - Upload exam csv + cross-checked result download]

**If you run offline coding competitions — attendance and ranking in one record:** In CESS, programming competitions are all offline, so you need to know in one place: who registered, who actually showed up, and how they scored.

Here is how it works - Students save their coding platform handle once in their profile. They register for the competition like any other activity. On contest day, they scan attendance in the room. After the contest, the organizer imports results and they link to the same profile. On the Progress page, students see their score and ranking alongside their participation detail.

> [SCREENSHOT PLACEHOLDER P7: Competition collage - Profile handle + Progress with score and ranking]

---

## 3. Built From Real Requirements — Tell Us Yours

If your activities need something custom — a special check-in flow, a different review step, or whatever — just let me know.

If it helps real activities run smoother, I'm happy to build it in.

## 4. Let's Pilot It With Your Next Activity

You don't need to change how your department works. Give us one upcoming activity.

We set up your department in 5 minutes, help you publish it, and stand with you on session day for the first check-in. Afterward, you get a clean attendance report for your stamp decisions.




