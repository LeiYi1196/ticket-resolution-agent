# Runbook: VPN Access & Connectivity

**Owner team:** networking
**Applies to:** GlobalProtect VPN on Windows and macOS

## Common issues

### Cannot connect / "GlobalProtect connection failed"
1. Confirm the user is on a working internet connection (open https://example.com in a browser).
2. The corporate VPN portal is `vpn.corp.example.com`. If this does not resolve, it is a DNS issue, not a VPN issue.
3. Ask the user to fully quit GlobalProtect (right-click tray icon → Disable, then Quit) and relaunch.
4. If they recently changed their password, GlobalProtect caches the old one — they must re-enter credentials.

### "Your account is not allowed to use VPN"
- VPN access is gated by the `vpn-users` Azure AD group. New employees are added during onboarding, but contractors are not added by default.
- To grant access, the manager must approve and the request is fulfilled by the **identity** team (group membership), not networking.
- Group membership changes take up to 30 minutes to propagate.

### MFA prompt not arriving
- VPN login requires Microsoft Authenticator push approval. If no push arrives, have the user open the Authenticator app manually and check for a pending request.
- If the user has a new phone, MFA must be re-registered first (see password-reset runbook).

## Escalation
- Portal `vpn.corp.example.com` unreachable for multiple users → P1, escalate to networking immediately (possible gateway outage).
- Single user, access-group related → reassign to identity.
