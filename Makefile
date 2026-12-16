.PHONY: install demo drafts queue test workflows check-n8n samples

install:
	python -m pip install -r requirements.txt

demo:            ## whole cycle offline, then open the queue with `make queue`
	python demo.py

drafts:          ## stop with the e-mails waiting for approval
	python demo.py --until drafts

queue:
	uvicorn docbridge.api:app --port 8000

test:
	python -m pytest -q

workflows:       ## rebuild workflows/*.json from scripts/build_workflows.py
	python scripts/build_workflows.py

check-n8n:       ## run the 3 workflows in a real n8n (needs n8n installed; see README)
	python scripts/check_workflows_in_n8n.py

samples:
	python scripts/make_samples.py
