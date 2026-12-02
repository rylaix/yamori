# Security policy

## Reporting a vulnerability

Please report security problems privately, through
[GitHub's private vulnerability reporting](https://github.com/rylaix/yamori/security/advisories/new),
not in a public issue. Include what you found, how to reproduce it, and which version you used
(Settings → Updates shows it). You'll get an answer within a week.

Things worth reporting include a way for a post, an export file or a network response to run
code, write outside the data folder, escape the bubblewrap sandbox, or open a link without the
confirmation dialog, and any problem with how releases are built or verified.

## Supported versions

Only the latest release gets fixes. Yamori checks for new releases once a day, and Lunari tells
you when one is out.

## Verifying a release

Every release is built by GitHub Actions from a signed tag, in an isolated reusable workflow
that signs the build's provenance (SLSA Build Level 3). The maintainer approves each release
before it is published, and published releases can't be changed. To check a download:

```bash
sha256sum -c --ignore-missing SHA256SUMS
gh attestation verify Yamori-*.AppImage -R rylaix/yamori \
    --signer-workflow rylaix/yamori/.github/workflows/build.yml
```
