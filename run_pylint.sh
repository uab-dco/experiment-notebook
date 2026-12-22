#!/bin/bash
# Run pylint discarding known (uninteresting) "problems"

pylint --good-names="i,cp,k,v,df,ex" enb |& grep -v "Undefined variable '_column_name' (undefined-variable)"
