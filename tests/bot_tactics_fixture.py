"""Bot tactics document for tests that start server rounds."""
import os

# The document bot_tactics.empty() describes: no behavior rules, no maps.
EMPTY_PATH = os.path.join(
    os.path.dirname(os.path.abspath(__file__)), 'fixtures',
    'empty_bot_tactics.json')
