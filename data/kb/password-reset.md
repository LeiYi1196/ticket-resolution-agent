# Runbook: Password Reset, Account Lockout & MFA

**Owner team:** identity
**Applies to:** corporate Microsoft 365 / Entra ID accounts

## Self-service password reset (preferred)
1. Direct the user to `https://aka.ms/sspr`.
2. They enter their work email and complete one registered verification method (Authenticator, SMS, or alternate email).
3. New password must be at least 12 characters, with upper/lowercase, a digit, and a symbol; it cannot reuse the last 5 passwords.
4. After reset, the user must update the cached password on VPN and any mail clients.

## Account locked out
- Accounts lock for 30 minutes after 10 failed sign-in attempts. The lock clears automatically — advise the user to wait, or an identity admin can unlock immediately from the Entra admin center.
- Repeated lockouts from unknown locations may indicate a compromise → treat as account_security and escalate to the security team.

## MFA reset (lost or new phone)
- If the user lost access to all MFA methods, self-service will not work. An identity admin must revoke existing methods and the user re-registers at `https://aka.ms/mfasetup`.
- Verify identity before resetting MFA: require a video call or manager confirmation. Never reset MFA from an email request alone.

## Escalation
- Identity verification cannot be completed → escalate, do not auto-resolve.
- Suspected compromise → reassign to security.
