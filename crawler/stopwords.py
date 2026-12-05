# English stopwords plus words that show up on almost every web page
# (navigation, legal, social) and so say nothing about the topic.
# Note: words here are matched *after* plural stripping in topics._norm.

_english = """
a about above after again against all almost also although always am among an and
another any anyone anything are aren't around as at be became because become been
before being below between both but by can can't cannot could couldn't did didn't do
does doesn't doing don't done down during each either else enough even ever every
few for from further get gets getting give given go going gone got had hadn't has
hasn't have haven't having he he'd he'll he's her here here's hers herself him himself
his how how's however i i'd i'll i'm i've if in into is isn't it it's its itself just
keep kind know last least less let let's like likely made make makes many may maybe me
might more most mostly much must mustn't my myself near need never new next no nor not
nothing now of off often on once one only onto or other others otherwise ought our
ours ourselves out over own per perhaps put quite rather really right said same say
says see seem seems several shall shan't she she'd she'll she's should shouldn't show
since so some something sometime still such sure take than that that's the their
theirs them themselves then there there's these they they'd they'll they're they've
thing things think this those though through thus to together too toward towards
under until up upon us use used using very via want was wasn't way we we'd we'll we're
we've well went were weren't what what's whatever when when's where where's whether
which while who who's whom whose why why's will with within without won't would
wouldn't yes yet you you'd you'll you're you've your yours yourself yourselves
also already around back come comes coming day days easy first good great help
however lot lots part people place time times year years week weeks month months
today told according added including include includes based big small little long
able across actually along among anything away best better bit different end far
find found free full get go hard high important keep large later look looking low
main making mean means most move much new old open order own point possible pretty
real run set side simple start still sure thing top try turn type usually whole work
""".split()

_web = """
click here read more menu home page site website privacy policy cookie cookies terms
conditions copyright rights reserved sign login log account subscribe newsletter
email share facebook twitter instagram pinterest youtube linkedin tiktok follow
skip content search close video videos image images photo photos advertisement ad ads
related story stories loading javascript browser http https www com html amp
cart wishlist shipping return returns customer customers review reviews rating ratings
star stars item items product products price prices sold seller sellers buy shop
navigation sponsored feedback learn blog blogs post posts article articles
percent majority overwhelming nearly roughly approximately recent recently
""".split()

_raw = set(_english) | set(_web)
# also add the plural-stripped form so lookups after normalisation match
STOPWORDS = _raw | {w[:-1] for w in _raw if w.endswith("s") and len(w) > 3}
