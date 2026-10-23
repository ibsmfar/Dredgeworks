# Seagate and Mac storage incident

## Current operating rule and why it matters

All external-drive access is prohibited. The current Zeta work uses local artifacts only. No drive read, write, mount check, driver change, repair, or probe was performed for this handoff. Family photos outside ML are irreplaceable; the user could not back up about 882GB to available storage. Do not treat this drive as disposable because the research directory can be recreated.

The user has no second computer, no replacement cable, and cannot connect directly to the Mac without the hub. Repeatedly insisting on those unavailable options frustrated them and did not isolate a cause. A future recovery discussion needs explicit user scope, realistic resources and precise evidence, rather than casually launching modifying filesystem tools.

## Device and chronology

Historical device: Seagate Backup Plus Drive / BUP Slim SL, NTFS, roughly 1.5TB, about 881.94GB used and 618.36GB free in an October 2 screenshot. Historical partition `/dev/disk4s1` and serial BCBC77F1-BC77A494. Device numbers change; never target disk4 blindly. Connected through a powered DisplayLink hub/adapter because Mac ports are USB-C. User changed USB3/USB2 ports and power outlet. Hub could stay on while drive LED went out. Sometimes USB enumerated but no usable disk appeared, sometimes volume looked mounted yet stat/open failed, sometimes a reconnect after closing the NTFS app mounted successfully.

User said the drive was about a decade old, lightly used until the past month. They reported responsible ejecting in the later incident; earlier handoff mentioned historical unplugging habits but no proven cause. Do not blame the user, infer a specific interrupted write, or say age alone establishes hardware failure.

Earlier Paragon mounting stalled; explicit authorization disabled Paragon and tested Apple's native read-only NTFS access. Some preparation resumed, but later read failures persisted. A successful fallback did not repair the media or prove Paragon was the sole cause. User hypotheses included room interference, Wi-Fi disconnects, power, and overheating. No direct evidence isolated those hypotheses.

## Exact saved failure evidence

October 9 comparison: Aug11 p001 manifest readable (682 bytes) while both stat and open on its `2026-08-11.hsp3` returned Errno5 Input/output error. Aug12, Aug13, and Aug15 sample archives each returned their first65,536 bytes during the same interval. Those successful prefixes rule out total loss of all drive access then, not corruption later in each file. Earlier intermittent failures also involved those dates.

Apple UVFSService / livefiles_ntfs.dylib logged `plugin_fsops_lookup: Error while invoking lookup vnop: Input/output error (5)`. This is below the model, label code, and archive decoder. It cannot be explained by a LightGBM objective mistake.

A Paragon ufsd_NTFS read-only comparison reproduced Aug11 stat EIO while reading an Aug13 prefix. Therefore Apple handler alone is not a complete explanation. It does not isolate media versus metadata, transport, bridge or driver interaction.

USB storage logs recorded endpoint0x81 timeout0xe00002d6 and repeated0xe0005000 pipe stalls with zero transferred bytes. These are failed transport/storage requests, not a literal cable-defect diagnosis. A first-coin restart-from-beginning read stalled on an Aug10 manifest with a30-second timeout; another first-coin pass made zero record progress. They weaken an explanation limited to a single Aug11 payload location without proving a broad hardware cause.

A five-minute interval reportedly completed131 samples,127 distinct verified records,zero failures and no USB/mount changes. Later failures returned. Fifteen18-byte USB GET_DESCRIPTOR DEVICE requests succeeded over about30seconds with no disk read/reset/detach/interface claim. Control endpoint response is different from successful bulk storage and filesystem access.

The user authenticated a64KiB raw partition-start read: `sudo /bin/dd if=/dev/rdisk4s1 of=/dev/null bs=4096 count=16`;16records read/written to /dev/null in3.265278seconds. This establishes that small region was readable then. It does not certify the disk, all metadata, or the archived files. The earlier automated raw read had been denied root permissions; user sudo success should not be confused with that initial tool failure.

A read-only remount and changing the wall outlet did not consistently cure the failure. A mounted GUI indicator and LED state are insufficient evidence that a requested file is readable. Conversely, USB response alone does not imply the partition has been enumerated/mounted. Distinguish each layer.

## Filesystem metadata checker

User-supplied command after unmount: `sudo /Library/Filesystems/ufsd_NTFS.fs/Contents/Resources/fsck_ufsd_NTFS -n /dev/rdisk4s1`. Output explicitly said Running chkntfs in read-only mode, NTFS, dirty volume, verifying1,135,609records. It reported corrupt attribute-list type0x80 and multiple data attributes, including file0x65e1 ($UGM) missing a data attribute. It printed Deleting language despite -n. That wording is not proof deletions were committed. User cancelled; no completed clean health result or successful modifying repair is established.

This materially updates the older Oct9 handoff's statement that NTFS corruption had not been established then: metadata inconsistency is now an observed concern. The check alone cannot time its origin or distinguish stored metadata damage from corrupted/unreliable reads. No evidence certifies which family photos remain intact or recoverable. A dirty flag alone is not a quantified percentage of lost files.

Later read-only Paragon probe `ufsd_NTFS.util -p disk4s1 removable readonly` stalled in state U for nine minutes. GUI showed conflicting ExFAT information against earlier verified NTFS and disabled Mount. Settings interaction timed out. Saved evidence reports no checker/repair running, no settings changes, no external writes for that probe. Driver GUI instability does not eliminate other layers.

Tuxera/Seagate alternatives and local recovery professionals near east Toronto were discussed. No successful alternate software repair, professional diagnosis, full backup or restored filesystem is established. Do not invent a completed repair from the user's request to investigate one.

## Mac stalls and local filesystem uncertainty

Commands targeting local repository paths—rg, ls, combined report write/read verification, stat, and later ps—stopped returning. Earlier process inspection showed U, an uninterruptible kernel wait often associated with I/O. At that point path resolution onto external storage and the command service versus broader kernel state were not established. A combined save-and-verify hang cannot tell whether writing failed, reading failed, or the save actually completed before verification blocked.

The user restarted/shut down multiple times, including with the drive disconnected. Responsiveness returned enough to perform local fitting/analysis. No internal SSD corruption was established; equally, no full forensic scan certified every local file. Do not say the agent damaged the Mac or that all symptoms were preexisting without evidence. Explicitly separate newly observed hangs from unproven cause.

Preparation used a10GiB local free-space floor; reduced completion reported31.08GiB free and later snapshots around30GiB. These are historical capacity readings, not current free-space or SSD health. Missing LightGBM in venv-rl, resolving a Python interpreter symlink, and prior mixed OpenMP crashes were process/environment issues distinct from OS EIO.

## Preparation recovery and exclusions

Initial strict run reconstructed original features/labels/severity and stopped on file/shard errors. A preparation-only wrapper deferred one unprepared training coin:331VycXnNDfht9YBtvuFWD1krchZKePdNehV5kobpump, original ordinal4873, Aug11p001. Existing checkpoints and PROTOCOL were preserved; fits remained blocked.

Later user authorization permitted skipping unreadable shards/integrity failures while leaving original missing coins pending. Seed blocked policies included Aug11p001, Aug13p002/p003, Aug10p008, Aug12p006, Aug17p011. Wrapper and supervisor were recorded in `progress/skip_unreadable_20261010T015914Z`; they must not be replaced by the obsolete all runner. Sustained uninterruptible waits, broad failures, five consecutive fresh I/O failures, or localspace below10GiB were pause conditions. Actual process exit had to be checked before restart.

Original preparation finished the readable pass with6,423/6,500, stage awaiting_unreadable_coins,77pending. A preserved ERROR.json reports RuntimeError invalid shard record magic; that is an archive integrity/header check failure, not in itself proof of hardware damage. Different read errors, Zstd/header/checksum failures, and unknown missing-state errors must stay distinct. Earlier43pending was an intermediate count, not final scope.

User then explicitly excluded77 rather than substituting outcomes:8train,32selection,37evaluation. Reduced training was separate and entirely local. All pending identities/day breakdowns remain in original run progress/PENDING and reduced PROTOCOL; the old preparation must never be marked full DATA_READY based on reduced completion. The training slowdown came largely from reads/decoding/hangs, not550roundLightGBM taking a day.

## What can and cannot be concluded

Model/decoder code is excluded as the cause of OS lookup EIO. Complete loss of all access is excluded for intervals with simultaneous successful reads. Apple-only explanation is weakened by Paragon reproduction. Metadata inconsistency is supported. Unreadable media, controller/bridge, power/transport/hub/cable, and software interaction remain candidates. No100%-confidence physical cause was isolated. Thousands of earlier successful reads cannot certify unseen metadata/regions or eliminate intermittency; a new failure need not mean the user triggered corruption at that moment.

Current task boundary is protection and local research, not recovery. Before any future user-authorized recovery, preserve evidence, identify the current actual device, decide data-first recovery versus modifying repair, and disclose the difference. Do not repeatedly stress-probe, remount writable, format, or run fsck fix as a routine continuation. Do not repeat unsupported certainty that it is a cable problem.

## Local evidence pointers

`zeta/execution/evidence/storage_diagnostic_20261009/`: file_comparison_20261009T225545Z.json, elimination_20261009T225955Z.json, ntfs_lookup_logs_20261009T225955Z.txt, raw_vs_ntfs_20261009T225349Z.json, paragon_comparison_20261009T231152Z.json, usb_descriptor_20261009T234803Z.json, paragon_probe_20261010T044904Z.json. The original directory also contains historical scripts; do not execute probes.

`zeta/generated/zeta_3_20261009_v1/`: PROTOCOL,ERROR,status,preparation_progress,DEFERRED_SHARD, severity/, and progress/skip_unreadable_20261010T015914Z/{launch,scope,pending,error,stall,exit,completion records}. `zeta/generated/zeta_3_20261010_reduced_v1/`: retained/excluded protocol and validated completion. Legacy documents copied in this bundle include prior failed-report-save caveats and detailed day counts.
