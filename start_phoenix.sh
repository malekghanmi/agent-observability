#!/bin/bash
source ~/agent-env.sh
source $WORK/venvs/projet/bin/activate
mkdir -p $WORK/logs $WORK/phoenix
phoenix serve 2>&1 | tee -a $WORK/logs/phoenix.log
