# Role memory: qa

### M-001 · Test failure polarity explicitly
- **Pattern:** For retry helpers, assert both attempt count and whether the final exception re-raises.
- **Applies to:** billing.retry.*
- **Source:** approved · run ar_0002 · test_retry_reraises_on_final_failure
- **Anchors:** none
- **Status:** active · used 1× · last used r_init
