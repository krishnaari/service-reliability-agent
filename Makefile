.PHONY: install init eval test demo

install:
	pip install -e ".[dev]"

init:
	sra init

eval:
	sra eval

test:
	pytest -q

demo: init
	sra ask "Which nodes put the most customers at risk?"
	sra ask "Which nodes need a split?" --role planning
	sra ask "Seeing intermittent drops and low SNR after rain, how was this fixed before?" --role technician
