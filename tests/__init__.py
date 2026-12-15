import logging

# Keep test output clean; tests that care about logs use assertLogs.
logging.getLogger("puesto").addHandler(logging.NullHandler())
logging.getLogger("puesto").propagate = False
