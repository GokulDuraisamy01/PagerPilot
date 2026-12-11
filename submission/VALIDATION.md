# Final readiness validation

The repaired revision passes **193 unit tests and 17 integration tests**, with zero failures, errors or skipped cases. The integration suite uses real Postgres and container stacks, including deployed role/nonce isolation, Redis authentication, Docker target scoping, durable 401 audit rows, and dead-letter failure preservation.

All 12 shop faults recovered in real containers with a **local scripted model fixture**. F01 includes retrieval round two and F11 includes replanning. The fixture uses known answers and a 3-second stability window; these are plumbing checks, not new real-model performance results. Cases were collected across the full-matrix attempt and the resumed F09-F12 run. Two initial F09 failures and their explanations are retained.

Evidence:

- [Unit JUnit results](../evals/results/readiness_local/checks/unit.xml)
- [Integration JUnit results](../evals/results/readiness_local/checks/integration.xml)
- [Per-fault local validation summary](../evals/results/readiness_local/SUMMARY.md)
- [Preserved initial fixture failures](../evals/results/readiness_local/fixture_initial/README.md)
- [Repairs and reproduction commands](../docs/READINESS_CHANGES.md)

The 18-slide PDF was rendered and inspected after its security/limitations statements and subtitle contrast were corrected; the matching PowerPoint export was regenerated. Process logs contain 259 words for Alekya and 299 for Gokul, including headings. Each student should confirm their personal account before submitting.

Historical real-model recovery and injection traces remain separately dated and unchanged. Supplemental recording runs used the real configured model: the full-Chrome take resolved both demonstrated incidents; an earlier take resolved two incidents and safely escalated one narrow-retrieval rehearsal. These five recording episodes are not a fresh twelve-fault performance benchmark. The failed rehearsal is retained with the video evidence.

The final combined video includes all five advanced features, a live A1 prompt injection blocked by the G5 scanner, an actual unauthorized request with a durable audit row, and all 18 slides with captions. A live supplemental loader check added `rb-demo-001` through the production YAML validation/indexing path and read its identical content from a separate process. That check used local embeddings and made zero model calls. The temporary reference was subsequently removed by syncing the baseline corpus in the isolated recording stack; incident history was preserved.

See [recording notes](../docs/RECORDING_NOTES.md) for the supplied Piazza clarifications, removed waits, retakes and evidence scope. The remaining human steps are reviewing the final playback, confirming each individual process log, and uploading the artifacts to Brightspace.
