Test data for tools/sign-bootstrap.ps1: the same small script, signed by signtool with a THROWAWAY self-signed
code-signing certificate (made in memory, never in a certificate store, and discarded), then:

- `rfc3161-sha256.ps1`: timestamped by Certum's public TSA, RFC 3161, SHA-256 (`/tr http://time.certum.pl /td sha256`);
- `legacy.ps1`: the legacy Authenticode timestamp, a countersignature (`/t http://time.certum.pl`);
- `none.ps1`: no timestamp.

Everything in them is public: a certificate nobody holds a key for any more, and the TSA's token and chain.
Git must never change their bytes (worker-host/.gitattributes).
