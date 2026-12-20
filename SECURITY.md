# Security policy

This plugin holds an API key for each Hermes profile and lets an AI agent send prompts and reference
images to an images endpoint with it, so security reports are taken seriously.

## Reporting a vulnerability

Please report privately through GitHub's
[security advisory form](../../security/advisories/new) for this repository
rather than in a public issue. Include what an attacker can do, the steps that
reproduce it, and the Hermes version.

You should get an acknowledgement within a week. Fixes are released as a patch
version with a CHANGELOG entry that credits the reporter, unless you prefer not
to be named.

## Scope

In scope: anything that lets one Hermes profile act with another profile's key, or with a key that is
not its own (the process environment); that exposes a key (tool results, command lines, logs, errors,
redirects); that sends a key, a prompt or a reference image to a host other than the configured
endpoint; that uploads a file that is not an image; or that replaces or deletes a file the tool did not
create.

Out of scope: what the key itself allows (limit it at the provider); what the configured endpoint does
with prompts and images; an agent with shell access reading its own profile's files or environment, or
another profile's files when they share a Unix user; and people who can talk to the agent asking it to
use the access it was given.
