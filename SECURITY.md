# Security

Please report security problems privately, through **Report a vulnerability** on the repository's
Security tab, not in a public issue.

- Dockback runs as root, because it controls Docker and must keep the owners of the files it copies.
  Its settings file can run commands (`busy`), so only root should be able to change it.
- Copies contain the apps' own passwords. The folder that holds them is open to root only.
- Webhook addresses are read from separate files and are never printed.
