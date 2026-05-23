# Pi-Lite Digest Orchestration targets
.PHONY: digest-daily digest-weekly digest-all

digest-daily:
	PYTHONPATH=$(PWD) python3 scripts/digests/daily_health_digest.py

digest-weekly:
	PYTHONPATH=$(PWD) python3 scripts/digests/weekly_architecture_digest.py

digest-all: digest-daily digest-weekly
