# Reinstall edge cases (draft)
 
Base: v27.1.7 / 2b11298. This change deliberately does not change the
independent recovery guard, existing recovery markers, one-shot OTA flow,
or builder version. No firmware or complete SD package is distributed.

## Verified reinstall after uninstall

The installer accepts an existing factory startup backup for reinstatement
only if the existing recovery guard matches its pinned hash, the saved
factory backup matches the original recorded MD5 and the current stock
startup bytes, the backup is a regular non-symlink file with valid shell
syntax, and the internal successful factory-restore receipt exists.
The original backup and receipt are not overwritten. The previous
pre-uninstall startup link must match the known generated hook exactly;
otherwise it remains untouched and reinstallation stops. A verified
previous link is renamed to an exclusive same-filesystem archive directory,
synced, and retained so the unchanged guard can make a fresh link on the
next uninstall. Pending, failed, ambiguous and unverified states still
stop safely; no automatic purge of recovery evidence.

## Request media

Use the executing AppUpgrade's exact mounted root or an explicit exact
mounted root / AppUpgrade path argument. Conflicting requests stop.
When the stock updater copies AppUpgrade inland and provides no explicit
path, accept only a single eligible mounted root with a byte-identical
active launcher. A retired launcher or an archive alone is not a match.
No fallback to a different medium after an explicit request fails.

## DPI

The GUI 190 preset and command-line explicit 'default' now generate
AA_DPI.txt containing 190; the installer verifies the copy into the
candidate configuration. An omitted override still preserves the prior
setting. The previous v27.1.6/v27.1.7 installer and companion hashes are
accepted only for verifying existing SD contents, not new PC packages.

## Verification and remaining limits

Host fixture exercises actual guard and startup install block through
install, uninstall, reinstall, uninstall; archive interruption/retry,
incorrect original backup, missing restore receipt, and unknown prior
link remain fail-closed. Media selection fixtures cover multiple mounted
cards, copied launcher ambiguity, explicit requests and missing devices.
190 DPI overrides a persisted 240 setting in a synthetic candidate.
Actual OEM AppUpgrade argv/copy behavior, physical vehicle, power-loss
durability and Windows GUI are not validated by these tests.
