# Privacy statement: Stoodfast connector

*Draft for the owner to read and approve before it is published.*

The Stoodfast connector is read-only. It lets an AI assistant look things up in the public Stoodfast formula
library (https://stoodfast.com). It has no accounts and no sign-in, sets no cookies, shows no advertising and
contains no analytics or tracking code.

## What the connector receives

Only what the assistant sends in a tool call: a search phrase, a formula id, or the numbers to put into a formula.
It does not receive the conversation, files, contacts, location or any identifier of the person using the assistant.

## What the connector does with it

It answers the request from the public JSON files of stoodfast.com and returns the result. Searching and
computing happen inside the connector.

- **Hosted connector.** It fetches public files from stoodfast.com (for example the catalogue, or one formula's
  record). Those requests carry a file path and nothing about the person asking. The connector's code does not log
  or store the content of requests, and request logging is switched off in its configuration.
- **Local connector** (`uvx stoodfast-mcp`). It answers from a copy of the library on the user's own computer and
  contacts stoodfast.com only to refresh that copy when asked (`stoodfast update`), or to fetch the record of a
  formula id that the local copy does not hold. Search phrases and input numbers never leave the computer.

Nothing is sent to any other service, sold or shared.

## What other parties see

The hosted connector runs on a hosting provider's network (Cloudflare Workers in the reference set-up), and
stoodfast.com is served by a static host (GitHub Pages). As with any website, these providers process each request
in order to deliver it, which includes the network address it came from, and they may keep operational logs under
their own privacy policies. The assistant's own maker handles the conversation under its own policy.

## Data kept

None by the connector. The hosted connector holds copies of public Stoodfast files in memory for a few minutes so
that it does not fetch them again for every request; these copies contain no information about any user.

## Children, sensitive data and rights

The connector asks for no personal data and needs none to work. Do not put personal or confidential information
in a formula search. Because the connector keeps no personal data, there is nothing to access, correct or delete.

## Contact

Through https://stoodfast.com.

## Changes

If the connector ever begins to keep request logs or usage counts, this statement will be changed first, and the
change dated here.
