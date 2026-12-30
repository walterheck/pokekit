# Reporting a security issue

Use GitHub's private vulnerability reporting for suspected security issues.
On this repository, open **Security**, choose **Report a vulnerability** and
submit a private report. Keep vulnerability details out of public issues and
pull requests.

Examples include a website triggering phone input through the local server,
private run data leaking to another application, or a device command going
to the wrong phone.

Include the affected version or commit, operating system, expected behavior,
observed impact and steps to reproduce with synthetic data. Omit credentials,
device serials, clipboard contents, trainer identities, location information,
screenshots and private logs, even in a private report.

## If you see unexpected phone input

Use **Stop run** or create a file named `STOP` in the project directory.
Closing the browser tab leaves the server running. Disconnect USB if needed,
then check the game before resuming. An action already sent may have succeeded.
