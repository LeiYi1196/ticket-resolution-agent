# Runbook: Account Security & Phishing

**Owner team:** security
**Applies to:** suspected compromise, phishing, anomalous sign-ins

## Suspected phishing email
1. Tell the user **not** to click links or open attachments, and not to forward the message to others.
2. Have them report it with the **Report Phishing** button in Outlook (this sends it to the security team automatically).
3. If they already clicked a link or entered credentials, treat as a confirmed incident → P1, escalate to security immediately and force a password reset.

## Anomalous sign-in alert
- Entra ID risk alerts (impossible travel, unfamiliar location) are reviewed by the security team. Do not dismiss them.
- If the user confirms it was not them, immediately: revoke active sessions, force password reset, and require MFA re-registration. Reassign to security.

## Account locked due to suspicious activity
- Security may proactively lock an account. It can only be unlocked by the security team after review — the identity team must not unlock it.

## Golden rules
- Never reset credentials or MFA based on an email request alone; verify identity out-of-band.
- Any confirmed credential exposure is P1.

## Escalation
- All confirmed or suspected compromise → reassign to security; do not auto-resolve.
