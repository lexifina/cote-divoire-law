"""Reference texts named by the Constitution of Côte d'Ivoire (2016, as revised).

The preamble of the Constitution (loi n° 2016-886 du 8 novembre 2016) guarantees the rights set out in "la Charte des
Nations unies de 1945, la Déclaration universelle des droits de l'Homme de 1948, la Charte africaine des droits de
l'Homme et des Peuples de 1981 et ses protocoles additionnels, l'Acte constitutif de l'Union africaine de 2001".
This script recreates their French texts under international/<name>/ (one Markdown file per article, a preamble
file and a README) and, with --commit, makes one commit per instrument (Kind: reference).

It also writes constitution/notes.json (status of spent provisions, with official sources) with --notes.

Usage (stdlib only, Python 3.10+), from the repository root:
    python tools/constitution/append.py --cache <dir>            # fetch sources into <dir>, write files
    python tools/constitution/append.py --cache <dir> --commit   # ... and commit each instrument

Sources:
  - un.org/fr pages (born-digital HTML) for the UN Charter and the Universal Declaration of Human Rights; the
    articles are parsed from the page headings ("Article N") and paragraphs/list items.
  - The African Union's certified French copies (au.int treaty PDFs) are image scans; the checked transcriptions
    of those scans are kept in tools/constitution/sources/<name>.md and split here into article files.
    For the two protocols, a born-digital text (the African Union's own French edition of the Maputo Protocol; the
    Right to Education Initiative copy of the Court Protocol) was the typing base, corrected to the certified copy.
The sha256 of every source file used is listed in each instrument's README.md.
"""
import argparse, hashlib, html, os, re, subprocess, sys, urllib.request
from html.parser import HTMLParser

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), '..', '..'))
UA = {'User-Agent': 'Mozilla/5.0 (compatible; law-text-archiver)'}


class Blocks(HTMLParser):
    """Headings, paragraphs and list items in document order; <br> splits a block; <ol> items get their number."""

    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.blocks, self.buf, self.kind, self.ols = [], None, None, []

    def flush(self):
        if self.buf is not None:
            for txt in ''.join(self.buf).replace('\xa0', ' ').split('\x00'):
                txt = re.sub(r'\s+', ' ', txt).strip()
                if txt:
                    self.blocks.append((self.kind, txt))
        self.buf = None

    def handle_starttag(self, tag, a):
        a = dict(a)
        if tag in ('h1', 'h2', 'h3', 'h4', 'p'):
            self.flush(); self.buf, self.kind = [], tag
        elif tag == 'ol':
            self.flush(); self.ols.append(['latin' if 'latin' in (a.get('class') or '') else 'dec', 0])
        elif tag == 'li':
            self.flush()
            if self.ols:
                o = self.ols[-1]; o[1] += 1
                lab = '%d.' % o[1] if o[0] == 'dec' else '%s)' % chr(96 + o[1])
            else:
                lab = '-'
            self.buf, self.kind = [lab + ' '], 'li'
        elif tag == 'br' and self.buf is not None:
            self.buf.append('\x00')

    def handle_endtag(self, tag):
        if tag in ('h1', 'h2', 'h3', 'h4', 'p', 'li'):
            self.flush()
        elif tag == 'ol':
            self.flush()
            if self.ols:
                self.ols.pop()

    def handle_data(self, d):
        if self.buf is not None:
            self.buf.append(d)


def blocks(t, start, end):
    p = Blocks(); p.feed(t[start:end]); p.flush()
    return p.blocks


def parse_un(t, last_article):
    """Units (preamble + articles) and the chapter/section structure of a un.org/fr instrument page."""
    a = t.rfind('<h2', 0, t.find('>Préambule<'))
    la = t.find('>Article %s<' % last_article)
    b = min(x for x in (t.find('</section>', la), t.find('class="col-sm-3"', la)) if x > 0)
    units, struct, head, cur = [], [], None, None
    for kind, txt in blocks(t, a, b):
        am = re.fullmatch(r'Article (premier|\d+)', txt) if kind[0] == 'h' else None
        if am:
            n = 1 if am.group(1) == 'premier' else int(am.group(1))
            cur = {'key': 'art-%03d' % n, 'title': txt, 'body': []}
            units.append(cur)
            if head:
                struct.append((head, n)); head = None
        elif kind[0] == 'h' and txt == 'Préambule':
            cur = {'key': 'preambule', 'title': 'Préambule', 'body': []}; units.append(cur)
        elif kind[0] == 'h' and txt.startswith('Chapitre'):
            head, cur = txt, None
        elif kind[0] == 'h' and not (cur and cur['key'] == 'preambule'):
            head = (head + ' / ' if head else '') + txt
        elif cur is not None:
            cur['body'].append(txt)
    return units, struct


def parse_un_note(t):
    a = t.find('>Note liminaire<'); b = t.find('>Préambule<')
    return [x for k, x in blocks(t, a + 1, b) if k == 'p']


def parse_achpr(t):
    """The French text on achpr.au.int: <strong>Preambule</strong>, part/chapter headings in capitals, ARTICLE N."""
    j = t.find('ARTICLE 68')
    a = t.rfind('<p', 0, t.rfind('Preambule', 0, j)); b = t.find('</div>', j)
    units, struct, head, cur = [], [], None, None
    for kind, txt in blocks(t, a, b):
        m = re.fullmatch(r'ARTICLE (\d+)', txt)
        if m:
            n = int(m.group(1))
            cur = {'key': 'art-%03d' % n, 'title': 'Article %d' % n, 'body': []}; units.append(cur)
            if head:
                struct.append((head, n)); head = None
        elif txt == 'Preambule':
            cur = {'key': 'preambule', 'title': 'Préambule', 'body': []}; units.append(cur)
        elif re.match(r'(PREMIERE|DEUXIEME|TROISIEME) PARTIE|CHAPITRE ', txt):
            head = (head + ' / ' if head else '') + txt.strip()
        elif txt.startswith('Adoptée par la dix-huitième'):
            cur = {'key': 'formule-finale', 'title': 'Formule finale', 'body': [txt]}; units.append(cur)
        elif cur is not None:
            if cur['key'] == 'formule-finale':
                cur['body'][-1] += ' ' + txt
            else:
                cur['body'].append(txt)
    return units, struct


def parse_md(src):
    """A transcription: '# Préambule' / '# Article N' headings, '## ...' structure headings (before an article) or
    article titles (right after its heading, kept in the article file), paragraphs."""
    units, struct, head, cur = [], [], None, None
    for blk in re.split(r'\n\s*\n', src.strip()):
        blk = blk.strip()
        if blk.startswith('## ') and cur is not None and cur['key'].startswith('art-') and all(
                b.startswith('## ') for b in cur['body']):
            cur['body'].append(blk)
        elif blk.startswith('## '):
            head = (head + ' / ' if head else '') + blk[3:].strip(); cur = None
        elif blk.startswith('# '):
            title = blk[2:].strip()
            m = re.fullmatch(r'Article (premier|Premier|\d+)', title)
            if m:
                n = 1 if m.group(1).lower() == 'premier' else int(m.group(1))
                cur = {'key': 'art-%03d' % n, 'title': title, 'body': []}
                if head:
                    struct.append((head, n)); head = None
            else:
                cur = {'key': 'preambule' if title == 'Préambule' else re.sub(r'[^a-z0-9]+', '-', title.lower()).strip('-'),
                       'title': title, 'body': []}
            units.append(cur)
        elif cur is not None:
            cur['body'].append(re.sub(r'\s*\n\s*', ' ', blk))
    return units, struct


PROT_COURT = 'protocole-cour-africaine-des-droits-de-l-homme-et-des-peuples'
PROT_WOMEN = 'protocole-droits-de-la-femme-en-afrique'
NOT_IN_FORCE = ("Autres protocoles à la Charte, non en vigueur au 2026-12-10 selon les fiches de traités de l'Union "
                "africaine (aucune date d'entrée en vigueur) et non repris ici : droits des personnes âgées (2016), "
                "droits des personnes handicapées (2018), droit des citoyens à la protection sociale et à la sécurité "
                "sociale (2022), aspects spécifiques du droit à une nationalité et éradication de l'apatridie (2024).")
PROT_INTRO = ("Protocole additionnel à la Charte africaine des droits de l'homme et des peuples, texte de référence "
              "nommé par la Constitution de la République de Côte d'Ivoire (préambule : « la Charte africaine des droits "
              "de l'Homme et des Peuples de 1981 et ses protocoles additionnels » ; les droits définis dans ces textes "
              "« sont promus, protégés et garantis »). Ce n'est pas un texte de droit ivoirien promulgué ; il est "
              "conservé ici pour lire la Constitution.")
INSTRUMENTS = [
    dict(name='charte-des-nations-unies', title='Charte des Nations Unies',
         url='https://www.un.org/fr/about-us/un-charter/full-text', kind='un', last='111',
         author='Conférence des Nations Unies sur l\'Organisation internationale <charter-1945@un.org.invalid>',
         date='1945-10-24', adopted='1945-06-26 (San Francisco)',
         text_as_of='1973-09-24 (amendements aux articles 23, 27, 61 et 109 entrés en vigueur en 1965, 1968 et 1973)',
         body="Organisation des Nations Unies; signée à San Francisco le 26 juin 1945, entrée en vigueur le 24 octobre 1945. "
              "La Côte d'Ivoire est Membre des Nations Unies depuis le 20 septembre 1960."),
    dict(name='declaration-universelle-des-droits-de-l-homme', title="Déclaration universelle des droits de l'homme",
         url='https://www.un.org/fr/about-us/universal-declaration-of-human-rights', kind='un', last='30',
         author='Assemblée générale des Nations Unies <resolution-217-a-iii@un.org.invalid>',
         date='1948-12-10', adopted='1948-12-10 (résolution 217 A (III), Paris)', text_as_of='1948-12-10',
         body="Assemblée générale des Nations Unies, résolution 217 A (III) du 10 décembre 1948."),
    dict(name='charte-africaine-des-droits-de-l-homme-et-des-peuples',
         title="Charte africaine des droits de l'homme et des peuples",
         url='https://au.int/sites/default/files/treaties/36390-treaty-0011_-_african_charter_on_human_and_peoples_rights_f.pdf',
         sha256='8f69882f62667b9e08aed199e596cabc9dd650a731abf8d904282b943a977ff8', kind='scan',
         author="Conférence des chefs d'État et de gouvernement de l'OUA <achpr-1981@au.int.invalid>",
         date='1986-10-21', adopted="juin 1981 (Nairobi), 18e Conférence des chefs d'État et de gouvernement de l'OUA",
         text_as_of='1986-10-21',
         body="Organisation de l'Unité africaine; adoptée à Nairobi en juin 1981, entrée en vigueur le 21 octobre 1986 "
              "(dates de l'Union africaine).",
         extra=["Protocoles additionnels en vigueur : voir ../" + PROT_COURT + "/ et ../" + PROT_WOMEN + "/ ; "
                "les autres protocoles ne sont pas en vigueur (voir ces deux dossiers).",
                "Texte : copie certifiée conforme de l'Union africaine (image numérisée, 18 pages), transcrite et "
                "vérifiée mot à mot contre deux lectures OCR de cette copie ; les mots restants ont été lus sur les "
                "images des pages. Les coquilles de la copie certifiée sont conservées (par ex. « dégrandants », "
                "art. 5 ; « globablement », art. 12 ; « l'huamnité », art. 22 ; « échant », art. 45).",
                "Article 23, paragraphe 1 : la copie certifiée porte une marque d'insertion après « Africaine » sans "
                "texte lisible ; le texte publié sur le site de la Commission africaine porte « Africaine est "
                "applicable aux rapports entre les Etats »."]),
    dict(name='acte-constitutif-de-l-union-africaine', title="Acte constitutif de l'Union africaine",
         url='https://au.int/sites/default/files/treaties/7758-treaty-0021_-_CONSTITUTIVE_ACT_OF_THE_AFRICAN_UNION_F.pdf',
         sha256='14f1002afa5aaa7766ffbbd29b962504fca44df4fe36e64e6ff5e89d741adee9', kind='scan',
         author="Conférence des chefs d'État et de gouvernement de l'OUA <constitutive-act-2000@au.int.invalid>",
         date='2001-05-26', adopted='2000-07-11 (Lomé)', text_as_of='2001-05-26',
         body="Union africaine; adopté à Lomé le 11 juillet 2000, entré en vigueur le 26 mai 2001 (article 28 ; "
              "date de l'Union africaine).",
         extra=["Texte : copie certifiée conforme de l'Union africaine (image numérisée, 19 pages), transcrite et "
                "vérifiée mot à mot contre deux lectures OCR de cette copie ; numérotation des paragraphes et des "
                "alinéas lue sur les images des pages.",
                "Le Protocole sur les amendements à l'Acte constitutif (2003) n'est pas en vigueur et n'est pas repris ici."]),
    dict(name=PROT_COURT,
         title="Protocole relatif à la Charte africaine des droits de l'homme et des peuples portant création d'une "
               "Cour africaine des droits de l'homme et des peuples",
         url='https://au.int/sites/default/files/treaties/36393-treaty-0019_-_protocol_to_the_african_charter_on_human_'
             'and_peoplesrights_on_the_establishment_of_an_african_court_on_human_and_peoples_rights_f.pdf',
         sha256='9b1c20a0da62d38192228dc08c030c0e2b92fbcca17d4089668e448994457f81', kind='scan',
         author="Conférence des chefs d'État et de gouvernement de l'OUA <court-protocol-1998@au.int.invalid>",
         date='2004-01-25', adopted='1998-06-10 (Ouagadougou)', text_as_of='2004-01-25',
         intro=PROT_INTRO,
         body="Organisation de l'Unité africaine; adopté à Ouagadougou le 10 juin 1998, entré en vigueur le 25 janvier "
              "2004 (article 34, paragraphe 3 ; dates de l'Union africaine).",
         method='Transcribed from a born-digital copy of the text, checked word by word against two OCR readings of\n'
                'the certified copy (page scan); differing words read from the page images and the certified wording kept.',
         extra=["Côte d'Ivoire : signé le 9 juin 1998, ratifié le 7 janvier 2003, instrument déposé le 21 mars 2003 ; "
                "déclaration au titre de l'article 34, paragraphe 6, déposée en 2013 et retirée en 2020 (liste "
                "officielle de l'Union africaine : <https://au.int/sites/default/files/treaties/36393-sl-PROTOCOL_TO_"
                "THE_AFRICAN_CHARTER_ON_HUMAN_AND_PEOPLESRIGHTS_ON_THE_ESTABLISHMENT_OF_AN_AFRICAN_COURT_ON_HUMAN_AND_"
                "PEOPLES_RIGHTS_0.pdf>).",
                "Texte : copie certifiée conforme de l'Union africaine (image numérisée, 13 pages). Le texte numérique "
                "publié par la Right to Education Initiative (sha256 `709695dcff664ad7569c180845114e08b4219a45877318e9"
                "ac9c597df6765154`) a servi de base de saisie ; il a été vérifié mot à mot contre deux lectures OCR de la "
                "copie certifiée, et les mots divergents ont été lus sur les images des pages. Le libellé de la copie "
                "certifiée est conservé, coquilles comprises (« RELATIONS ENTRE », art. 2 ; « stiupulées », art. 18 ; "
                "« cent quatre-vingt (180) jours », art. 20 ; « élit sont Président », art. 21 ; « quatre-vingt (90) "
                "jours », art. 28).",
                NOT_IN_FORCE]),
    dict(name=PROT_WOMEN,
         title="Protocole à la Charte africaine des droits de l'homme et des peuples relatif aux droits de la femme en "
               "Afrique",
         url='https://au.int/sites/default/files/treaties/37077-treaty-0027_-_protocol_to_the_african_charter_on_human_'
             'and_peoples_rights_on_the_rights_of_women_in_africa_f.pdf',
         sha256='53bb6ff72400638519fc3d81fc5801b43d3e15afa2eae2231ee4ec742c4c9488', kind='scan',
         author="Conférence de l'Union africaine <maputo-protocol-2003@au.int.invalid>",
         date='2005-11-25', adopted="2003-07-11 (Maputo), 2e session ordinaire de la Conférence de l'Union",
         text_as_of='2005-11-25', intro=PROT_INTRO,
         body="Union africaine; adopté à Maputo le 11 juillet 2003, entré en vigueur le 25 novembre 2005 (article 29 ; "
              "date de l'Union africaine).",
         method='Transcribed from the text layer of the African Union\'s own French edition, checked word by word against\n'
                'two OCR readings of the certified copy (page scan); differing words read from the page images and the\n'
                'certified wording kept.',
         also=['international/charte-africaine-des-droits-de-l-homme-et-des-peuples/README.md'],
         extra=["Côte d'Ivoire : signé le 27 février 2004, ratifié le 5 octobre 2011, instrument déposé le 9 mars 2012 "
                "(liste officielle de l'Union africaine : <https://au.int/sites/default/files/treaties/37077-sl-PROTOCOL_"
                "TO_THE_AFRICAN_CHARTER_ON_HUMAN_AND_PEOPLES_RIGHTS_ON_THE_RIGHTS_OF_WOMEN_IN_AFRICA.pdf>).",
                "Texte : copie certifiée conforme de l'Union africaine (image numérisée, 22 pages). La couche texte de "
                "l'édition française publiée par l'Union africaine (<https://au.int/sites/default/files/documents/30920-"
                "doc-protocole_french.pdf>, sha256 `b5191504a16ada74908d0ba3bb0501f77eb5a31ebc1c6594bff9af77fbe7e82f`) a "
                "servi de base de saisie ; elle a été vérifiée mot à mot contre deux lectures OCR de la copie certifiée, "
                "et les mots divergents ont été lus sur les images des pages. Là où cette édition diffère de la copie "
                "certifiée, le libellé certifié est retenu (art. 4, paragraphe 2, point j : « n'est pas exécutée à la "
                "femme enceinte » ; art. 30, paragraphe 4 : « adoptées par la Conférence à la majorité simple »).",
                NOT_IN_FORCE]),
]


def check_scan(ins, cache):
    """Fetch the AU certified copy and check it is the file the transcription was made from."""
    raw = fetch(ins['url'], os.path.join(cache, ins['name'] + '.pdf'))
    h = hashlib.sha256(raw).hexdigest()
    if h != ins['sha256']:
        print('warning: %s differs from the copy transcribed (%s)' % (ins['url'], h))


def fetch(url, path):
    if not os.path.exists(path):
        with urllib.request.urlopen(urllib.request.Request(url, headers=UA), timeout=120) as r:
            data = r.read()
        with open(path, 'wb') as f:
            f.write(data)
    with open(path, 'rb') as f:
        return f.read()


def write(path, text):
    os.makedirs(os.path.dirname(path), exist_ok=True)
    with open(path, 'w', encoding='utf-8', newline='\n') as f:
        f.write(text)


def build(ins, cache):
    folder = os.path.join(ROOT, 'international', ins['name'])
    notes = []
    if ins['kind'] == 'achpr':
        raw = fetch(ins['url'], os.path.join(cache, ins['name'] + '.html'))
        units, struct = parse_achpr(raw.decode('utf-8'))
        shas = [(ins['url'], hashlib.sha256(raw).hexdigest())]
    elif ins['kind'] == 'un':
        raw = fetch(ins['url'], os.path.join(cache, ins['name'] + '.html'))
        t = raw.decode('utf-8')
        units, struct = parse_un(t, ins['last'])
        notes = parse_un_note(t) if '>Note liminaire<' in t else []
        shas = [(ins['url'], hashlib.sha256(raw).hexdigest())]
    else:
        check_scan(ins, cache)
        src = open(os.path.join(ROOT, 'tools', 'constitution', 'sources', ins['name'] + '.md'), encoding='utf-8').read()
        units, struct = parse_md(src)
        shas = [(ins['url'], ins['sha256'])]
    files = []
    for u in units:
        fn = u['key'] + '.md'
        write(os.path.join(folder, fn), '# %s\n\n%s\n' % (u['title'], '\n\n'.join(u['body'])))
        files.append((u['title'], fn))
    if notes:
        write(os.path.join(folder, 'note-liminaire.md'), '# Note liminaire\n\n%s\n' % '\n\n'.join(notes))
        files.append(('Note liminaire (note officielle sur les amendements)', 'note-liminaire.md'))
    arts = sum(1 for u in units if u['key'].startswith('art-'))
    lines = ['# %s' % ins['title'], '',
             ins.get('intro') or
             "Texte de référence nommé par la Constitution de la République de Côte d'Ivoire (préambule : les droits "
             "définis dans ce texte « sont promus, protégés et garantis »). Ce n'est pas un texte de droit ivoirien "
             "promulgué ; il est conservé ici pour lire la Constitution.", '',
             '- Instrument : %s' % ins['body'],
             '- Adoption : %s' % ins['adopted'],
             '- En vigueur : %s' % ins['date'],
             '- Texte à jour au : %s' % ins['text_as_of'],
             '- Langue : français (texte faisant foi)',
             '- Source officielle : <%s>' % ins['url']]
    lines += ['- %s' % x for x in ins.get('extra', [])]
    lines += ['- sha256 de la source : ' + ', '.join('`%s`' % h for _, h in shas),
              '- Unités : préambule et %d articles' % arts, '']
    if struct:
        lines += ['## Plan', '', '| Titre | Premier article |', '| --- | ---: |']
        lines += ['| %s | %d |' % (h.replace('|', '/'), n) for h, n in struct]
        lines += ['']
    lines += ['## Fichiers', '', '| Disposition | Fichier |', '| --- | --- |']
    lines += ['| %s | [%s](%s) |' % (a, b, b) for a, b in files]
    write(os.path.join(folder, 'README.md'), '\n'.join(lines) + '\n')
    return folder, arts


def commit(ins, arts):
    d = ins['date']
    clamped = d < '1970-01-01'
    env = dict(os.environ, GIT_AUTHOR_NAME=ins['author'].split(' <')[0],
               GIT_AUTHOR_EMAIL=ins['author'].split(' <')[1].rstrip('>'),
               GIT_AUTHOR_DATE=('1970-01-01T12:00:00+0000' if clamped else d + 'T12:00:00+0000'),
               GIT_COMMITTER_NAME='Lexifina', GIT_COMMITTER_EMAIL='cote-divoire-law@lexifina.com')
    env.pop('GIT_COMMITTER_DATE', None)
    msg = '%s (texte de référence nommé par la Constitution)\n\n%s; préambule et %d articles, texte français.\n' \
          'Nommé par le préambule de la Constitution du 8 novembre 2016.\n\n' % (ins['title'], ins['body'].rstrip('.'), arts)
    if ins['kind'] == 'scan':
        msg += (ins.get('method') or 'Transcribed from the certified copy (page scan), checked word by word against two '
                'OCR readings;\nthe remaining words read from the page images.') + \
               ' Source file: tools/constitution/sources/%s.md\n\n' % ins['name']
    msg += 'In-force: %s\nSource: %s\nKind: reference\n' % (d, ins['url'])
    if ins.get('sha256'):
        msg += 'Source-sha256: %s\n' % ins['sha256']
    if ins['text_as_of'][:10] != d:
        msg += 'Text-as-of: %s\n' % ins['text_as_of'][:10]
    if clamped:
        msg += 'Date-note: author date clamped to 1970-01-01; true date %s\n' % d
    git = ['git', '-C', ROOT, '-c', 'user.name=Lexifina', '-c', 'user.email=cote-divoire-law@lexifina.com']
    paths = ['international/' + ins['name'], 'tools/constitution/append.py']
    if ins['kind'] == 'scan':
        paths.append('tools/constitution/sources/%s.md' % ins['name'])
    paths += ins.get('also', [])
    subprocess.run(git + ['add', '--sparse'] + paths, check=True)
    subprocess.run(git + ['commit', '-q', '-m', msg], check=True, env=env)


NOTES = {
    "status": [
        {"provision": "Article 182 (Assemblée nationale ; la part du Sénat n'est pas datée ici)",
         "state": "spent",
         "by": "Élection des députés à l'Assemblée nationale du 6 mars 2021 (résultats provisoires : décision "
               "n° 002/CEI/EDAN/CC du 9 mars 2021 ; contentieux : décisions du Conseil constitutionnel de mars 2021, "
               "par ex. n° CI-2021-EL-133/25-03/CC/SG du 25 mars 2021)",
         "date": "2021-03-06",
         "source": "https://www.conseil-constitutionnel.ci/sites/default/files/"
                   "decision_133-el-2021_du_25.03.2021_monney_georges_yves.pdf"},
    ],
    "notes": [],
}
NOTES_LINE = ('Statut des dispositions (dispositions épuisées, etc.) : [notes.json](notes.json) - article 182 '
              '(mandat du Parlement prorogé jusqu\'aux élections) épuisé, pour l\'Assemblée nationale, par l\'élection des députés du 6 mars 2021.')


def write_notes():
    import json
    folder = os.path.join(ROOT, 'constitution')
    write(os.path.join(folder, 'notes.json'), json.dumps(NOTES, ensure_ascii=False, indent=2) + '\n')
    readme = os.path.join(folder, 'README.md')
    t = open(readme, encoding='utf-8').read()
    if NOTES_LINE not in t:
        write(readme, t.rstrip('\n') + '\n\n' + NOTES_LINE + '\n')


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument('--cache', required=True)
    ap.add_argument('--only', nargs='*')
    ap.add_argument('--commit', action='store_true')
    ap.add_argument('--notes', action='store_true', help='write constitution/notes.json and its README line only')
    a = ap.parse_args()
    os.makedirs(a.cache, exist_ok=True)
    if a.notes:
        write_notes()
        return
    for ins in INSTRUMENTS:
        if a.only and ins['name'] not in a.only:
            continue
        folder, arts = build(ins, a.cache)
        print(ins['name'], arts, 'articles')
        if a.commit:
            commit(ins, arts)


if __name__ == '__main__':
    main()
