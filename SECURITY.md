# Security Policy

## Supported Versions

Only the latest release of hookreel receives security fixes.

## Reporting a Vulnerability

Please do not open a public issue for security problems. Report them privately using GitHub private vulnerability
reporting on this repository: open the **Security** tab, choose **Report a vulnerability**, and submit the form. You
will receive a response through that advisory thread.

Include the affected version, the steps to reproduce, and the expected and actual behaviour. If the report involves
recorded webhook payloads, remove any real secrets or personal data before sharing them.

The local database stores request headers, which may contain secrets such as signing keys, API tokens and session
cookies. Do not commit the database, the `.hookreel/` directory, or any export of recorded deliveries to a
repository, and do not attach them to issues or pull requests.
