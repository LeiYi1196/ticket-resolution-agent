# Runbook: Access Management & Permissions

**Owner team:** identity
**Applies to:** group membership, shared drives, application access

## Requesting access to a shared drive or folder
1. Access to shared drives is controlled by Azure AD security groups, not by individual permissions.
2. The user must request membership in the relevant group; the **data owner** approves.
3. Find the owner via the access request portal `https://access.corp.example.com`. Self-service requests route to the owner automatically.
4. Once approved, membership propagates within 30 minutes; the user may need to sign out and back in.

## Application access (SaaS apps)
- Access to apps like Salesforce, Workday, or Jira is provisioned via Entra ID app assignment.
- Request through the access portal; license cost (if any) is charged to the requester's cost center and needs manager approval.

## Leaver / mover (offboarding & role change)
- On a role change, old group memberships are **not** removed automatically — the manager must request removal to maintain least privilege.
- Offboarding revokes all access on the last working day; this is handled by an automated joiner-mover-leaver workflow, not ad hoc.

## Escalation
- Group/app membership changes → reassign to identity (owner approval required).
- Anything touching privileged/admin roles → escalate for review; never auto-grant.
