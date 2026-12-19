# Hidden acceptance tests (R6)

One folder per scenario whose answer key says the code must change. OpsPilot never sees these
files: its code tools read only data/customer_code (or the customer's GitHub repo). They grade
a fix OpsPilot proposes:

- `acceptance.json`: the service and running version, and a reference fix (search/replace
  edits) that a human would write.
- `test_acceptance.py`: must FAIL on the running version and PASS once fixed (with the
  customer's own tests still passing). `scripts/check_customer_tests.py` proves both.
