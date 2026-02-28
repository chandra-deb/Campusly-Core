# WeChat WebView & Web Security Headers — Learning Guide

## Overview
During debugging the "Unable to confirm the security of this page" error in WeChat's in-app browser (WebView), we discovered that **security headers alone don't guarantee trust**. WeChat has a **separate verification system** based on domain reputation and trust signals.

---

## 1. What is WeChat WebView?

### Definition
WeChat WebView is the **embedded browser engine** inside the WeChat app that renders web pages when users click links shared in WeChat.

### Why It Matters
- Different from Chrome/Safari on your phone
- Has **stricter security policies** than standard browsers
- Trusts only pre-verified domains
- Makes its own certificate validation decisions

### User Experience
When you open a link from WeChat:
1. WeChat checks if the domain is "safe"
2. If domain isn't whitelisted → "Unable to confirm the security of this page"
3. User can optionally continue, but it looks dangerous

---

## 2. HTTP Security Headers Explained

### What Are They?
Security headers are HTTP response headers sent by the server to tell the browser/WebView how to behave for security.

### Common Headers

#### **Strict-Transport-Security (HSTS)**
```
Strict-Transport-Security: max-age=31536000; includeSubDomains; preload
```

**What it does:**
- Tells browser: "Only allow HTTPS connections to this domain"
- `max-age=31536000` — how long to remember (in seconds, ~1 year)
- `includeSubDomains` — apply to all subdomains
- `preload` — opt into Google's HSTS preload list

**Why it matters:**
- Prevents MITM (man-in-the-middle) attacks
- Forces encrypted connections
- `preload` flag signals to WeChat that domain is verified

**Learning point:** This is the **most important header** for WeChat trust.

---

#### **X-Frame-Options**
```
X-Frame-Options: SAMEORIGIN
```

**What it does:**
- Controls if the page can be embedded in an `<iframe>`
- `DENY` — no one can embed it (even WeChat's WebView might reject)
- `SAMEORIGIN` — only same-origin can embed
- `ALLOWALL` — anyone can embed (less secure)

**Why WeChat rejects it:**
- WeChat internally wraps pages in frame-like contexts
- `DENY` tells WeChat "don't show my page" → warning

**Learning point:** Don't use `DENY` for public-facing sites.

---

#### **X-XSS-Protection**
```
X-XSS-Protection: 1; mode=block
```

**What it does:**
- Legacy header for older browsers to detect XSS attacks
- `1` — enable XSS protection
- `mode=block` — block the page if XSS detected (not just sanitize)

**Why obsolete:**
- Modern browsers use Content-Security-Policy (CSP) instead
- But older WebView engines (WeChat uses old versions) still check for it

**Learning point:** Include this for backwards compatibility with old WebView.

---

#### **Referrer-Policy**
```
Referrer-Policy: same-origin
```

**What it does:**
- Controls what "Referer" header is sent when user clicks a link
- `same-origin` — only send referer for same-site navigation
- `strict-origin-when-cross-origin` — more restrictive (WeChat may reject)

**Why it matters:**
- Privacy header (don't leak referrer info to third-party sites)
- WeChat prefers `same-origin` because it's less restrictive

**Learning point:** Stricter isn't always better; WeChat has specific preferences.

---

#### **Content-Security-Policy (CSP)** (Advanced)
```
Content-Security-Policy: default-src 'self' https:; script-src 'self' 'unsafe-inline' https:;
```

**What it does:**
- Whitelist what resources the page can load (scripts, images, etc.)
- Prevents inline script injection attacks
- Can be very granular

**Why it matters:**
- Modern security standard
- Tells browsers exactly what's allowed
- Helps WeChat trust the page

**Learning point:** Complex but powerful; optional for MVP.

---

#### **X-DNS-Prefetch-Control**
```
X-DNS-Prefetch-Control: off
```

**What it does:**
- Tells browser whether to pre-resolve DNS for links on the page
- `off` — don't prefetch (privacy/security)
- `on` — do prefetch (faster but leaks intent)

**Why it matters:**
- Privacy signal (prevents tracking via DNS prefetch)
- Azure uses this; WeChat may check for it

**Learning point:** Small but shows attention to security details.

---

#### **X-Content-Type-Options**
```
X-Content-Type-Options: nosniff
```

**What it does:**
- Prevents browser from trying to "guess" the content type
- Stops attacks where `.txt` file is delivered as `.js`
- `nosniff` — strictly follow the Content-Type header

**Why it matters:**
- Prevents MIME type confusion attacks
- Standard security practice

**Learning point:** Always include this for production.

---

### Header Comparison: Azure vs Your Domain

We discovered Azure domain **works in WeChat** with these headers:

| Header | Azure (✅ Works) | Your Domain (❌ Failed) |
|--------|------------------|----------------------|
| HSTS | `max-age=...; includeSubDomains; **preload**` | ❌ No preload |
| X-Frame-Options | ❌ Not set | SAMEORIGIN ❌ |
| Referrer-Policy | `same-origin` | `strict-origin-when-cross-origin` ❌ |
| X-DNS-Prefetch | `off` | ❌ Not set |

**Key insight:** Azure domain is in Google's HSTS preload list → WeChat trusts it by default.

---

## 3. HSTS Preload List Explained

### What Is It?
A **hardcoded list maintained by Google** of domains that are "pre-verified" to be HTTPS-only and trustworthy.

### Where It's Used
- Chrome, Firefox, Safari, Edge all ship with this list
- WeChat checks this list for trust signals
- Android system uses it

### The List
- https://hstspreload.org/
- Contains ~180,000 domains
- Continuously updated

### How to Get Your Domain On It

1. **Ensure HTTPS is working perfectly**
2. **Add this to Caddyfile:**
   ```
   Strict-Transport-Security: max-age=31536000; includeSubDomains; preload
   ```
3. **Visit https://hstspreload.org/**
4. **Enter your domain and submit**
5. **Wait 4-8 weeks for inclusion** (it takes time)

### Why It Matters
- Once preloaded, all browsers/WebViews trust your domain
- WeChat recognizes preloaded domains
- No more warnings

---

## 4. Certificate Trust Chain Explained

### The Chain
```
Your Certificate (issued by Let's Encrypt)
    ↓
Let's Encrypt Certificate
    ↓
Root Certificate Authority (e.g., DST Root CA X3)
    ↓
Operating System's Trust Store
```

### What We Checked
```bash
curl -vI https://nuistcams.me 2>&1 | grep -i "verify"
# Output: TLSv1.3 (IN), TLS handshake, CERT verify (15)
#         SSL certificate verify ok.
```

This means:
- ✅ Certificate is valid
- ✅ Signature chain is correct
- ✅ Certificate hasn't expired
- ✅ Domain matches certificate

**But:** Valid certificate ≠ WeChat trust

---

## 5. Domain Verification in WeChat Backend

### The Problem
WeChat maintains its own **trust database** separate from certificate authorities.

### How WeChat Decides
1. **Is domain in HSTS preload list?** → Trusted ✅
2. **Is domain registered in WeChat Official Account?** → Trusted ✅
3. **Has domain been scanned by WeChat security?** → Trusted/Risky
4. **Is domain new/unknown?** → ⚠️ Warning shown

### How to Fix (Long-term)
1. Register official account at https://mp.weixin.qq.com/
2. Complete domain verification
3. Wait for WeChat's security scan
4. Submit for preload list once stable

### What We Did
Our domain `nuistcams.me`:
- ✅ Has valid SSL certificate
- ✅ Sends correct security headers
- ✅ Works over HTTPS
- ❌ **Not in WeChat's prefetch list**
- ❌ **Not in HSTS preload (yet)**

---

## 6. Why HTTP vs HTTPS Matters for WeChat

### The Setup
- User shares link from WeChat WITHOUT explicit `https://`
- WeChat adds `http://` by default
- Caddy redirects `http://` → `https://`
- But WeChat sees the initial HTTP request as a security problem

### The Solution
- Ensure links are **always shared with full `https://` protocol**
- Use `Upgrade-Insecure-Requests` header to auto-upgrade HTTP to HTTPS
- Or configure redirect more aggressively (though Caddy already does this)

**Learning point:** Protocol matters; can't just rely on redirects for WebView.

---

## 7. Reverse Proxy & Header Stripping

### The Setup
```
WeChat → Caddy (reverse proxy, :443)
         └→ Backend FastAPI (:8000 internal)
```

### What Can Happen
Headers set by Caddy might be:
- Stripped by reverse_proxy directive
- Overridden by backend
- Not applied to specific routes

### How We Debugged
```bash
# Check what Caddy is actually serving
curl -I https://nuistcams.me

# Check what Caddy's admin API says it loaded
docker exec caddy curl -s http://localhost:2019/config/ | jq .
```

**Learning point:** Verify actual HTTP responses, not just config files.

---

## 8. Mixed Content Detection

### Definition
When a page loaded over **HTTPS includes resources (scripts, images) loaded over HTTP**.

### Why Browsers Block It
- User thinks page is secure
- But one resource is unencrypted
- Attacker could intercept that resource

### How to Fix
- Ensure **all URLs are HTTPS**
- Use relative URLs: `/api/data` instead of `http://api.example.com/data`
- Check browser console for mixed content warnings

**Related:** CSP header can help catch these errors.

---

## 9. CORS (Cross-Origin Resource Sharing)

### Definition
Mechanism that lets one domain request resources from another domain.

### Headers
```
Access-Control-Allow-Origin: https://example.com
Access-Control-Allow-Methods: GET, POST, PUT, DELETE
Access-Control-Allow-Headers: Content-Type, Authorization
```

### Why WeChat Cares
- If your Flutter app makes API calls, CORS must be configured
- WeChat's WebView enforces CORS strictly
- Missing CORS → requests blocked

### Quick Fix
```caddyfile
Access-Control-Allow-Origin "*"
```

**Warning:** `*` allows any origin; more restrictive is better.

---

## 10. How to Debug Web Security Issues

### Command 1: Inspect Headers
```bash
curl -I https://nuistcams.me
```
Output:
```
strict-transport-security: max-age=31536000; includeSubDomains; preload ✅
x-frame-options: SAMEORIGIN ✅
```

### Command 2: Verbose Output
```bash
curl -vI https://nuistcams.me 2>&1 | grep -i "ssl\|tls\|certificate"
```

### Command 3: Check Caddy's Running Config
```bash
docker exec caddy curl -s http://localhost:2019/config/ | jq .
```

### Command 4: Validate Config Syntax
```bash
docker exec caddy caddy validate --config /etc/caddy/Caddyfile
```

### Command 5: Test in Browser DevTools
1. Open F12 → Network tab
2. Reload page
3. Click on the request
4. Go to **Response Headers** section
5. Verify all security headers are present

### Command 6: Check Certificate Details
```bash
openssl s_client -connect nuistcams.me:443 -showcerts
```

---

## 11. Summary Table: Security Header Best Practices

| Header | Value | Purpose | WeChat Sensitive? |
|--------|-------|---------|-------------------|
| `Strict-Transport-Security` | `max-age=31536000; includeSubDomains; preload` | HTTPS enforcement + preload signal | ✅ YES |
| `X-Content-Type-Options` | `nosniff` | Prevent MIME sniffing | ✅ Maybe |
| `X-XSS-Protection` | `1; mode=block` | Legacy XSS prevention (old browsers) | ✅ YES (old WebView) |
| `X-Frame-Options` | `SAMEORIGIN` | Allow framing only same-origin | ⚠️ Can be problematic with WebView |
| `Referrer-Policy` | `same-origin` | Privacy: don't leak referrer | ✅ YES |
| `X-DNS-Prefetch-Control` | `off` | Privacy: don't prefetch DNS | ✅ Reputation signal |
| `Content-Security-Policy` | Varies | Whitelist safe resources | ✅ Modern security standard |

---

## 12. Next Steps for Your Project

### Short-term (Week 1)
- [ ] Copy updated Caddyfile to server
- [ ] Restart Caddy
- [ ] Verify headers with `curl -I`
- [ ] Test in real WeChat if possible
- [ ] Ensure all app links use `https://`

### Medium-term (Month 1)
- [ ] Monitor domain reputation (Google Safe Browsing, Phishtank)
- [ ] Consider registering WeChat Official Account
- [ ] Complete domain verification in WeChat backend

### Long-term (Month 3+)
- [ ] Submit domain to HSTS preload list (https://hstspreload.org/)
- [ ] Wait 4-8 weeks for inclusion
- [ ] Once preloaded, WeChat warnings disappear automatically

---

## 13. Resources to Learn More

### Official Docs
- [MDN: HTTP Headers](https://developer.mozilla.org/en-US/docs/Web/HTTP/Headers)
- [OWASP: Security Headers](https://owasp.org/www-project-secure-headers/)
- [Google: HSTS Preload](https://hstspreload.org/)
- [Caddy: Response Headers](https://caddyserver.com/docs/caddyfile/directives/header)

### WeChat Specific
- [WeChat Official Account Dev Docs](https://developers.weixin.qq.com/)
- [WeChat Domain Verification](https://mp.weixin.qq.com/)

### Testing Tools
- [SSL Labs: Analyze SSL](https://www.ssllabs.com/ssltest/)
- [Security Headers: Header Check](https://securityheaders.com/)
- [Google Safe Browsing Check](https://transparencyreport.google.com/safe-browsing/search)

### Concepts
- [Certificate Authority Trust](https://en.wikipedia.org/wiki/Certificate_authority)
- [TLS/SSL Handshake](https://en.wikipedia.org/wiki/Transport_Layer_Security)
- [MITM Attacks](https://en.wikipedia.org/wiki/Man-in-the-middle_attack)

---

## 14. Key Takeaways

1. **HSTS Preload is Key** — More important than individual headers for WeChat
2. **Headers ≠ Trust** — Valid certificates don't guarantee WebView acceptance
3. **Domain Reputation Matters** — New domains get warnings; pre-verified ones don't
4. **WeChat Has Its Own Rules** — Doesn't follow standard browser security model
5. **Time is Required** — Getting trusted takes weeks/months (HSTS preload, security scans)
6. **Check Multiple Angles** — Headers, cert chain, domain reputation, WebView preferences

---

## Questions to Explore Later

- What happens if a domain is in the HSTS preload list but certificate expires?
- How does certificate pinning work and why would WeChat use it?
- What is the difference between preload list and dynamic trust evaluation?
- How do corporate firewalls affect WebView security checks?
- Can you request early inclusion in HSTS preload for urgent cases?

