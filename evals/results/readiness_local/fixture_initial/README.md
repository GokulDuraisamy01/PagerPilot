# Preserved local-fixture failure

F09 was initially escalated without executing an action. The scripted grader declared the retrieved chunks sufficient even though the scripted planner's required `rb-api-003` citation was absent. The production citation guard rejected both steps on both attempts.

This exposed an inconsistency in the local known-answer fixture, not a real-model performance result. The fixture now requests another search when its required runbook is missing; no production retrieval, citation, approval or permission guard was disabled. The initial refusal trace is retained here, and the corrected local run is stored one directory above.

A subsequent attempt found an old pending approval from the interrupted episode. New alerts joined that open incident, so the harness reported no newly detected incident. That trace is retained as `F09_pending_episode.json`. The validation driver now rejects superseded approvals through the real UI after a clean reset; Triage stops planning if a fresh observation shows the shop already recovered. It does not approve stale actions or erase checkpoints/nonces.
