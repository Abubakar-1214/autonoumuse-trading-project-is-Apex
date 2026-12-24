import glob, os

for f in glob.glob(os.path.join(os.path.dirname(__file__), '*.txt')):
    s = open(f, encoding='utf-8').read()
    s = s.replace(chr(92) + 'n', chr(10))
    s = s.replace(chr(92) + '"', '"')
    s = s.replace(chr(92) + '$', '$')
    open(f, 'w', encoding='utf-8').write(s)
    print(f, len(s))
