# Scheduler interface runner

`runner.py` owns schedule registration and its background lifecycle. It
registers the injected portfolio report at 07:00 KST (preceded by unresolved
strategy-order reconciliation when configured), the order report at 07:00
US/Eastern converted to KST, a post-after-market order reconciliation job at
20:15 US/Eastern converted to KST (09:15 EDT / 10:15 EST), periodic rebalancing
every five minutes, and a DST reschedule check at 00:05 KST each day. The check
replaces the ET-anchored jobs when the ET-to-KST conversion changes after DST.

`start()` clears old jobs and does not create a second thread. `stop()` signals
the loop, clears jobs, and joins briefly. Manual order triggers delegate only
to the injected order runner.
