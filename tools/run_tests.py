import sys,unittest
from tools.runtime import configure
if __name__=='__main__':
    configure()
    result=unittest.TextTestRunner(verbosity=2).run(unittest.defaultTestLoader.discover('tests'))
    sys.exit(not result.wasSuccessful())
