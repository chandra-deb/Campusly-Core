"""Branded HTML rendering for Campusly transactional emails.

Uses table-based layout and inline styles for broad email-client support.
The brand gradient (#E63946 -> #FF8C42) appears in the header banner, CTA
button and bottom accent bar. The app icon is loaded from the public frontend
static path (or EMAIL_LOGO_URL when explicitly configured).
"""
import html
from datetime import datetime, timezone

from app.core.config import settings

BRAND_PRIMARY = "#E63946"
BRAND_SECONDARY = "#FF8C42"
# Keep the outer canvas white so the email blends into the mail client pane
# instead of showing as a large grey box around the card.
BRAND_BACKGROUND = "#FFFFFF"
BRAND_SURFACE = "#FFFFFF"
BRAND_TEXT = "#1A1A1A"
BRAND_MUTED = "#666666"
BRAND_HINT = "#999999"
BRAND_BORDER = "#EEEEEE"
BRAND_CODE_BG = "#FFF4EE"
BRAND_CODE_BORDER = "#FFD2B3"
BRAND_TAGLINE = "Your campus life, one tap away"
FONT_STACK = (
    "'Plus Jakarta Sans', -apple-system, BlinkMacSystemFont, 'Segoe UI', "
    "Arial, sans-serif"
)
MONO_FONT = "'Courier New', Courier, monospace"


def _brand_name() -> str:
    return html.escape(settings.APP_NAME or "Campusly")


def logo_url() -> str:
    """Public URL for the Campusly app icon in email headers."""
    configured = (settings.EMAIL_LOGO_URL or "").strip()
    if configured:
        return configured
    base = (settings.FRONTEND_BASE_URL or "").strip().rstrip("/")
    return f"{base}/static/icon-192.png" if base else ""


def _cta_html(label: str, url: str) -> str:
    if not label or not url:
        return ""
    safe_url = html.escape(url, quote=True)
    safe_label = html.escape(label)
    return f"""
    <table role="presentation" cellpadding="0" cellspacing="0" border="0" style="margin:8px 0 4px;">
      <tr>
        <td style="border-radius:999px;background-color:{BRAND_PRIMARY};background-image:linear-gradient(90deg,{BRAND_PRIMARY} 0%,{BRAND_SECONDARY} 100%);">
          <a href="{safe_url}" style="display:inline-block;padding:12px 26px;border-radius:999px;font-family:{FONT_STACK};font-size:14px;font-weight:700;line-height:1.2;color:#ffffff;text-decoration:none;">{safe_label}</a>
        </td>
      </tr>
    </table>
    """


def render_branded_email(
    *,
    heading: str,
    body_html: str,
    preheader: str = "",
    cta_label: str = "",
    cta_url: str = "",
    footer_note: str = "",
) -> str:
    """Wrap email content in the shared Campusly branded shell."""
    brand = _brand_name()
    safe_logo = html.escape(logo_url(), quote=True)
    safe_preheader = html.escape(preheader)
    safe_heading = html.escape(heading)
    safe_footer = html.escape(footer_note)
    year = datetime.now(timezone.utc).year
    cta = _cta_html(cta_label, cta_url)

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <title>{safe_heading}</title>
</head>
<body style="margin:0;padding:0;background-color:{BRAND_BACKGROUND};">
  <div style="display:none;max-height:0;overflow:hidden;mso-hide:all;font-size:1px;line-height:1px;color:{BRAND_SURFACE};opacity:0;">{safe_preheader}</div>
  <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" style="background-color:{BRAND_BACKGROUND};">
    <tr>
      <td align="center" style="padding:32px 16px;">
        <table role="presentation" width="600" cellpadding="0" cellspacing="0" border="0" style="width:100%;max-width:600px;border-collapse:separate;border-spacing:0;background-color:{BRAND_SURFACE};border:1px solid {BRAND_BORDER};border-radius:18px;overflow:hidden;">
          <tr>
            <td style="padding:24px 30px;border-radius:17px 17px 0 0;background-color:{BRAND_PRIMARY};background-image:linear-gradient(135deg,{BRAND_PRIMARY} 0%,{BRAND_SECONDARY} 100%);">
              <table role="presentation" cellpadding="0" cellspacing="0" border="0">
                <tr>
                  <td style="vertical-align:middle;">
                    <img src="{safe_logo}" width="50" height="50" alt="{brand}" style="display:block;width:50px;height:50px;border:2px solid #ffffff;border-radius:14px;background-color:#ffffff;box-sizing:border-box;">
                  </td>
                  <td style="padding-left:14px;vertical-align:middle;font-family:{FONT_STACK};color:#ffffff;">
                    <div style="font-size:22px;font-weight:800;line-height:1.2;">{brand}</div>
                    <div style="padding-top:2px;font-size:12px;font-weight:500;line-height:1.4;">{BRAND_TAGLINE}</div>
                  </td>
                </tr>
              </table>
            </td>
          </tr>
          <tr>
            <td style="padding:32px 32px 24px;font-family:{FONT_STACK};color:{BRAND_TEXT};">
              <h1 style="margin:0 0 16px;font-size:22px;line-height:1.3;font-weight:800;color:{BRAND_TEXT};">{safe_heading}</h1>
              {body_html}
              {cta}
              <p style="margin:26px 0 0;font-size:14px;line-height:1.6;color:{BRAND_MUTED};">— The {brand} Team</p>
            </td>
          </tr>
          <tr>
            <td style="height:6px;line-height:6px;font-size:0;border-radius:0 0 17px 17px;background-color:{BRAND_PRIMARY};background-image:linear-gradient(90deg,{BRAND_PRIMARY} 0%,{BRAND_SECONDARY} 100%);">&nbsp;</td>
          </tr>
        </table>
        <div style="max-width:600px;margin-top:18px;padding:0 12px;font-family:{FONT_STACK};font-size:12px;line-height:1.6;color:{BRAND_HINT};text-align:center;">
          <div>© {year} {brand} · {BRAND_TAGLINE}</div>
          {f'<div style="margin-top:4px;">{safe_footer}</div>' if safe_footer else ''}
        </div>
      </td>
    </tr>
  </table>
</body>
</html>"""


def render_code_email(
    *,
    heading: str,
    preheader: str,
    intro_html: str,
    code: str,
    details_html: str,
    footer_note: str = "",
) -> str:
    """Verification / password-reset email with a prominent one-time code."""
    body_html = f"""
    <p style="margin:0 0 18px;font-size:15px;line-height:1.65;color:{BRAND_MUTED};">{intro_html}</p>
    <table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0">
      <tr>
        <td align="center" style="padding:4px 0 22px;">
          <table role="presentation" cellpadding="0" cellspacing="0" border="0">
            <tr>
              <td align="center" style="padding:18px 28px;border:1px solid {BRAND_CODE_BORDER};border-radius:14px;background-color:{BRAND_CODE_BG};">
                <span style="font-family:{MONO_FONT};font-size:32px;line-height:1.2;font-weight:700;letter-spacing:8px;color:{BRAND_TEXT};">{html.escape(code)}</span>
              </td>
            </tr>
          </table>
        </td>
      </tr>
    </table>
    {details_html}
    """
    return render_branded_email(
        heading=heading,
        preheader=preheader,
        body_html=body_html,
        footer_note=footer_note,
    )


def render_notice_email(
    *,
    heading: str,
    message: str,
    cta_url: str = "",
    footer_note: str = "",
) -> str:
    """Plain-text notification wrapped in the branded layout."""
    escaped_message = html.escape(message).replace("\n", "<br>")
    body_html = (
        f'<p style="margin:0 0 18px;font-size:15px;line-height:1.7;color:{BRAND_TEXT};">'
        f"{escaped_message}"
        "</p>"
    )
    return render_branded_email(
        heading=heading,
        preheader=message[:120],
        body_html=body_html,
        cta_label="Open Campusly",
        cta_url=cta_url,
        footer_note=footer_note,
    )
