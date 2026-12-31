"""One table of facts per language: everything Clipper has to know to make Shorts for people who hear it. A new language is one more
entry here and, when its letters need one, a font in assets/fonts. Nothing about a country or its people stands here: that is
research (setups.py).

A language is offered only when every part works: speech to text with at most 1 wrong word in 10 (the published figures of ElevenLabs
Scribe v2, read on 31 December 2026; Whisper knows all of them), a font that draws it, a title check, search words. `no` says what is missing."""
from __future__ import annotations

import re
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

FONTS = Path(__file__).resolve().parent.parent / "assets" / "fonts"
_w = lambda text: frozenset(text.split())       # noqa: E731


@dataclass(frozen=True)
class Lang:
    name: str                                   # in English
    forms: tuple[str, ...]                      # ways to read it, the usual one first: the names of captions and titles
    script: str = "LATIN"                       # as unicodedata.name begins
    font: str = ""                              # file in assets/fonts, "" = the Latin fonts
    letter: str = "H"                           # a letter of full height
    words: frozenset = frozenset()              # small words and common title words: what tells a text in Latin letters apart
    bad: tuple[str, ...] = ()                   # strong words, masked in captions and titles (clean.py). English and Hindi stand there
    fillers: frozenset = frozenset()            # words that say nothing when a clip begins with them; with a comma: only when a pause follows (cutter.py)
    short: dict = field(default_factory=dict)   # like -> 4 searches for Shorts
    live: dict = field(default_factory=dict)    # like -> 2 searches for streams that have ended
    titles: tuple[str, ...] = ()                # patterns of titles; <...> on purpose: the AI copies real names
    about: tuple[str, str] = ("", "")           # a description and a social caption, as patterns
    say: tuple[str, str, str] = ("", "", "")    # end of part 1 in the picture, the line about it in the description, "20 min later"
    follow: tuple[str, ...] = ()                # "and", then wordings of the reason to follow under a video; {} = streamers' names (youtube.py)
    mix: tuple[str, ...] = ()                   # what speech recognition takes it for, and what people mix in: the same words sound alike
    tags: tuple[str, ...] = ()                  # usual hashtags in this language, true for any clip of a stream
    no: str = ""                                # why it is not offered yet


LANGS: dict[str, Lang] = {
    "en": Lang(
        "English", ("english",),
        words=_w("a an the and or but not no yes of to in on at for with from by his her he she it they them we us you your my me i is was are were am be been when what who whom how why which this that these those "
                 "just got gets get has have had him their its if up out off after before while will would can could cannot does did do so very most more than all every never ever first last best worst funny funniest "
                 "crazy laughing crying screaming scared shocked reacts trying tried thought says said finds wins loses lost dies kills beats meets about into over again back one two new old only still there here now then vs"),
        fillers=_w("um uh uhm umm erm hmm and but so, like, well, yeah, okay, ok, basically, actually, anyway,"),
        short={"gaming": ("gaming streamer funny moments", "streamer reacts gaming", "funny gaming clips", "streamer rage moments"),
               "irl": ("irl streamer funny moments", "streamer reaction clips", "just chatting funny moments", "irl stream stranger reacts"),
               "comedy": ("funny streamer clips", "comedy streamer moments", "streamer jokes", "streamer cannot stop laughing"),
               "talk": ("podcast clips funny", "podcast story time", "podcast hot take", "podcast guest confession")},
        live={"gaming": ("gaming live stream", "live gameplay"), "irl": ("irl live stream", "just chatting live"), "comedy": ("funny live stream", "comedy live stream"),
              "talk": ("live podcast", "talk show live stream")},
        titles=('a plain statement: "<streamer> finds out who took the last slice"', 'a question: "did <streamer> really just say that?"', 'a real quote with the name: "<streamer>: <words really said>"'),
        about=("<streamer> has one life left and still goes for the jump. The whole room is shouting to wait.", "the silence after that answer 😭"),
        follow=("and", "More clips of {} on this channel.", "New clips of {} all the time.", "{}: more live moments on this channel."),
        say=("PART {} ON THIS CHANNEL", "Part {}: on this channel, a few hours after Part {}.", "{} min later")),
    "hi": Lang(
        "Hindi", ("hinglish", "hindi", "english"), "DEVANAGARI", "NotoSansDevanagari-Black.ttf", "\u0915",
        fillers=_w("um uh hmm toh aur but to, matlab, yaani, yani, accha, acha, achha, yaar, okay, so, basically, हम्म तो और मतलब, यानी, यानि, अच्छा, यार,"),
        short={"gaming": ("hindi gaming streamer funny moments", "bgmi funny moments hindi", "hindi streamer reacts", "gta 5 hindi funny live"),
               "irl": ("hindi irl stream funny moments", "hindi streamer reaction", "hindi live stream funny", "hindi vlog live funny"),
               "comedy": ("hindi comedy streamer", "hindi streamer funny clips", "hindi roast live funny", "hindi streamer jokes"),
               "talk": ("hindi podcast clips", "hindi podcast funny moment", "hindi podcast story", "hindi podcast interview")},
        live={"gaming": ("hindi gaming live stream", "hindi live gameplay"), "irl": ("hindi irl live stream", "hindi just chatting live"), "comedy": ("hindi funny live stream", "hindi comedy live stream"),
              "talk": ("hindi live podcast", "hindi talk show live")},
        titles=('Hinglish: "<streamer> ne <creator> ki nakal utaar di 😂", "<streamer> ko last circle mein kisne maara?"',
                'English: "<streamer> reacts to <creator>\'s oldest video", a real quote with the name: "<streamer>: <words really said>"',
                'Hindi script: "<streamer> ने आख़िरी गोली से मैच जीत लिया"'),
        about=("<streamer> has one bullet left against a full squad and still goes for the push. The whole team is shouting to wait.", "uske baad ki khamoshi 😭"),
        say=("PART {} ISI CHANNEL PAR", "Part {}: isi channel par, Part {} ke kuch ghante baad.", "{} min baad")),
    "es": Lang(
        "Spanish", ("spanish",),
        words=_w("el la los las un una unos unas lo le les se su sus mi mis tu tus me te nos yo ella ellos nosotros ustedes de del al a en con por para sin sobre y o pero porque que qué quien quién cuando cuándo como cómo donde "
                 "dónde si sí no ni muy más mas ya es son era fue está esta este estos esto ese eso esa están hay ha han he hace hizo hacer tiene tienen quiere puede va voy vamos todo todos nada nadie algo siempre nunca hoy "
                 "ahora así casi mejor mejores peor momentos momento gracioso graciosos divertidos risa llora grita miedo jugando juega partida directo vivo susto enoja enojado pierde gana dice dijo primera vez hombre mujer amigo gente "
                 "puedo puedes podés sabes sabés crees creer hiciste dijiste mira mirá oye wey güey órale ándale mames manches neta chido chingón pinche padre cabrón boludo che vos sos tenés querés re parce parcero chimba bacano "
                 "tío tía vale hostia coño joder flipo guay venga pues entonces también tampoco literalmente juro caso cosa cosas jugada mucho mucha estoy estás somos era así aquí allá verdad claro nomás ahorita luego después antes"),
        bad=(r"put[ao]s?", r"mierda", r"joder", r"coño", r"cabr[oó]n(?:es)?", r"pendej[oa]s?", r"verga", r"ching(?:a|ar|ada|ado|ue)", r"culer[oa]s", r"gilipollas", r"maric[oó]n(?:es)?", r"hijueputa", r"follar"),
        fillers=_w("eh em mmm y pero pues, bueno, entonces, este,"),
        short={"gaming": ("streamer momentos divertidos jugando", "clips de streamers graciosos", "streamer se enoja jugando", "streamer reacciona videojuegos"),
               "irl": ("streamer en la calle momentos divertidos", "streamer reacciona clips", "charlando en directo momentos graciosos", "streamer irl gente reacciona"),
               "comedy": ("streamer humor clips", "streamer no puede parar de reír", "bromas streamer", "momentos graciosos en directo"),
               "talk": ("podcast clips español", "podcast historia graciosa", "podcast confesión invitado", "podcast entrevista momento")},
        live={"gaming": ("directo jugando", "en vivo gameplay español"), "irl": ("irl en directo español", "charlando en vivo"), "comedy": ("directo de humor", "en vivo comedia"),
              "talk": ("podcast en vivo", "entrevista en directo")},
        titles=('una frase simple: "<streamer> descubre quién se comió su pizza"', 'una pregunta: "¿<streamer> de verdad dijo eso?"', 'una cita real con el nombre: "<streamer>: <palabras que dijo>"'),
        about=("A <streamer> le queda una vida y aun así salta. Todos le gritan que espere.", "el silencio después de esa respuesta 😭"),
        tags=("directo", "streamers", "clipsdestreamers"),
        follow=("y", "Más clips de {} en este canal.", "Nuevos clips de {} todo el tiempo.", "{}: más momentos en directo en este canal."),
        say=("PARTE {} EN ESTE CANAL", "Parte {}: en este canal, unas horas después de la Parte {}.", "{} min después")),
    "pt": Lang(
        "Portuguese", ("portuguese",),
        words=_w("o os a as um uma uns umas do da dos das de no na nos nas ao aos em com por para pra pro sem e ou mas porque que quem quando como onde se não nao sim nem muito mais já é são era foi está esta este isso isto esse "
                 "essa ele ela eles elas eu você voce vocês tu me te meu minha meus seu sua seus sou tem têm tinha ter vai vou vamos fez faz fazer quer pode tudo todos nada ninguém sempre nunca hoje agora assim melhor melhores "
                 "pior momentos momento engraçado engraçados engraçada rir riu risada chora chorou gritou medo jogando jogou joga jogo susto perdeu ganhou disse falou vez cara gente amigo vivo reagindo reage"),
        bad=(r"porra", r"caralh[oa]s?", r"bucetas?", r"merda", r"fod(?:er|a|e|eu|ase|a-se|ido|ida)", r"cuz[aã]o", r"viad(?:o|os|inho)", r"arrombad[oa]s?", r"put[ao]s?", r"fdp", r"pqp", r"vsf"),
        fillers=_w("hum hã ahn e mas é, então, bom, tipo, aí,"),
        short={"gaming": ("streamer momentos engraçados jogando", "clipes de streamers engraçados", "streamer com raiva jogando", "streamer reagindo jogo"),
               "irl": ("streamer na rua momentos engraçados", "streamer reagindo clipes", "conversando na live engraçado", "live irl brasileiro engraçado"),
               "comedy": ("streamer humor clipes", "streamer não para de rir", "piada na live", "melhores momentos engraçados live"),
               "talk": ("cortes podcast engraçado", "podcast história engraçada", "cortes podcast polêmica", "podcast entrevista momento")},
        live={"gaming": ("live jogando ao vivo", "gameplay ao vivo português"), "irl": ("live irl ao vivo português", "só na conversa ao vivo"), "comedy": ("live engraçada ao vivo", "humor ao vivo live"),
              "talk": ("podcast ao vivo", "entrevista ao vivo")},
        titles=('uma frase simples: "<streamer> descobre quem comeu a pizza dele"', 'uma pergunta: "o <streamer> falou isso mesmo?"', 'uma fala real com o nome: "<streamer>: <palavras que ele disse>"'),
        about=("<streamer> só tem uma vida e mesmo assim pula. Todo mundo grita para esperar.", "o silêncio depois dessa resposta 😭"),
        tags=("aovivo", "cortes", "cortesdelive"),
        follow=("e", "Mais clipes de {} neste canal.", "Sempre novos clipes de {}.", "{}: mais momentos ao vivo neste canal."),
        say=("PARTE {} NESTE CANAL", "Parte {}: neste canal, algumas horas depois da Parte {}.", "{} min depois")),
    "fr": Lang(
        "French", ("french",),
        words=_w("le la les un une des du de au aux en dans sur avec sans pour par et ou mais car que qui quoi quand comment où pourquoi ne pas plus jamais toujours très est sont était a ont ai as il elle ils elles je tu nous vous on "
                 "me te se ce cette ces cet son sa ses mon ma mes ton ta tes leur tout tous rien fait faire va veut peut dit meilleur meilleurs pire moments moment drôle drôles rire rigole pleure hurle peur joue jouer jeu partie "
                 "perd gagne première fois trop encore gens ami qu c j n d l "
                 "suis es t s m vraiment sérieux ça là ben voyons donc tabarnak câlisse osti crisse tanné niaiser niaise pantoute ostie faque chum blonde malade fou folle ouais wesh frérot frère mec meuf truc ouf grave genre "
                 "ici alors parce avant après aussi même juste comme bien mal être avoir sais vois regarde attends arrête allez merci oui non"),
        bad=(r"putain", r"putes?", r"merde", r"conn(?:ard|arde|asse)s?", r"salopes?", r"encul[eé]e?s?", r"niquer?", r"nique ta m[eè]re", r"fdp", r"ntm", r"couilles?"),
        fillers=_w("euh heu hum et mais ben, bah, bon, alors, donc, genre, enfin,"),
        short={"gaming": ("streamer moments drôles jeu", "clips de streamers drôles", "streamer rage en jouant", "streamer réagit jeu vidéo"),
               "irl": ("streamer dans la rue moments drôles", "streamer réagit clips", "discussion en live drôle", "live irl français drôle"),
               "comedy": ("streamer humour clips", "streamer fou rire", "blague en live", "meilleurs moments drôles live"),
               "talk": ("podcast extrait drôle", "podcast histoire incroyable", "podcast confession invité", "podcast interview moment fort")},
        live={"gaming": ("live gaming français", "rediffusion live jeu vidéo"), "irl": ("live irl français", "discussion en direct français"), "comedy": ("live humour français", "émission drôle en direct"),
              "talk": ("podcast en direct français", "interview en live français")},
        titles=('une phrase simple : "<streamer> découvre qui a mangé sa pizza"', 'une question : "<streamer> a vraiment dit ça ?"', 'une vraie citation avec le nom : "<streamer> : <mots vraiment dits>"'),
        about=("Il reste une vie à <streamer>, et il saute quand même. Tout le monde lui crie d'attendre.", "le silence après cette réponse 😭"),
        tags=("endirect", "extrait", "clipfr"),
        follow=("et", "Plus de clips de {} sur cette chaîne.", "Toujours de nouveaux clips de {}.", "{} : d'autres moments en direct sur cette chaîne."),
        say=("PARTIE {} SUR CETTE CHAÎNE", "Partie {} : sur cette chaîne, quelques heures après la partie {}.", "{} min plus tard")),
    "de": Lang(
        "German", ("german",),
        words=_w("der die das den dem des ein eine einen einem einer und oder aber nicht kein keine ist sind war waren wird hat haben habe bin bist ich du er sie es wir ihr mich dich mir dir ihm ihn mein meine dein sein seine in im an "
                 "am auf aus bei mit nach von vom zu zum zur für über unter ohne wenn dann als wie was wer wo warum weil dass so sehr mehr noch schon nur auch immer nie alle alles nichts beste besten schlimmste lustig lustige "
                 "lustigste momente lacht weint schreit angst spielt spielen spiel verliert gewinnt sagt macht kann will muss jetzt hier mal doch"),
        bad=(r"schei(?:ß|ss)e?", r"fick(?:en|t|er|dich)?", r"arschl[oö]ch(?:er)?", r"arsch", r"hurens[oö]hne?", r"huso", r"fotzen?", r"wichser", r"schlampen?", r"nutten?", r"missgeburt"),
        fillers=_w("äh ähm hm hmm und aber also, naja, tja, so, ja,"),
        short={"gaming": ("streamer lustige momente gaming", "lustige streamer clips deutsch", "streamer rastet aus gaming", "streamer reagiert auf spiel"),
               "irl": ("streamer unterwegs lustige momente", "streamer reagiert deutsch clips", "just chatting lustig deutsch", "irl stream deutsch lustig"),
               "comedy": ("streamer lachanfall deutsch", "streamer witz deutsch", "lustigste stream momente deutsch", "comedy stream clips deutsch"),
               "talk": ("podcast ausschnitt lustig deutsch", "podcast geschichte deutsch", "podcast geständnis gast", "podcast interview clip deutsch")},
        live={"gaming": ("livestream gaming deutsch", "live gameplay deutsch"), "irl": ("irl livestream deutsch", "just chatting livestream deutsch"), "comedy": ("lustiger livestream deutsch", "comedy live deutsch"),
              "talk": ("podcast live deutsch", "talkshow livestream deutsch")},
        titles=('ein einfacher Satz: "<streamer> findet heraus, wer seine Pizza gegessen hat"', 'eine Frage: "Hat <streamer> das wirklich gesagt?"', 'ein echtes Zitat mit Namen: "<streamer>: <wirklich gesagte Worte>"'),
        about=("<streamer> hat nur noch ein Leben und springt trotzdem. Alle rufen, er soll warten.", "die Stille nach dieser Antwort 😭"),
        tags=("deutsch", "livestreamdeutsch"),
        follow=("und", "Mehr Clips von {} auf diesem Kanal.", "Immer neue Clips von {}.", "{}: mehr Live-Momente auf diesem Kanal."),
        say=("TEIL {} AUF DIESEM KANAL", "Teil {}: auf diesem Kanal, ein paar Stunden nach Teil {}.", "{} Min. später")),
    "it": Lang(
        "Italian", ("italian",),
        words=_w("il lo la i gli le un uno una di del della dello dei degli delle a al alla ai alle da dal dalla in nel nella con su sul sulla per tra fra e ed o ma se che chi cosa come quando dove perché perche non più piu è sono era "
                 "ha hanno ho hai io tu lui lei noi voi loro mi ti si ci vi mio mia tuo sua suo questo questa quello quella tutto tutti niente nessuno sempre mai oggi ora così molto troppo migliore migliori peggiore momenti momento "
                 "divertente divertenti ridere ride piange urla paura gioca giocare gioco partita perde vince dice fa fare va vuole può prima volta ancora già dopo"),
        bad=(r"cazz(?:o|i|ata|ate)", r"(?:vaf)?fanculo", r"stronz[oaei]", r"merda", r"puttan[ae]", r"coglion[ei]", r"minchia", r"froci[o]?"),
        fillers=_w("ehm mmm e ma allora, cioè, quindi, beh,"),
        short={"gaming": ("streamer momenti divertenti gioco", "clip streamer italiani divertenti", "streamer si arrabbia giocando", "streamer reagisce videogioco"),
               "irl": ("streamer in giro momenti divertenti", "streamer reagisce clip italiano", "chiacchiere in diretta divertenti", "live irl italiano divertente"),
               "comedy": ("streamer non smette di ridere", "battuta in live", "momenti più divertenti live italiano", "streamer comico clip"),
               "talk": ("podcast italiano clip divertente", "podcast storia incredibile italiano", "podcast confessione ospite", "podcast intervista momento")},
        live={"gaming": ("live gaming italiano", "diretta gameplay ita"), "irl": ("live irl italiano", "chiacchiere in diretta"), "comedy": ("live divertente italiano", "diretta comica"),
              "talk": ("podcast in diretta italiano", "intervista in diretta")},
        titles=('una frase semplice: "<streamer> scopre chi ha mangiato la sua pizza"', 'una domanda: "<streamer> l\'ha detto davvero?"', 'una citazione vera con il nome: "<streamer>: <parole dette davvero>"'),
        about=("A <streamer> resta una vita e salta lo stesso. Tutti gli gridano di aspettare.", "il silenzio dopo quella risposta 😭"),
        tags=("indiretta", "clipitaliane"),
        follow=("e", "Altre clip di {} su questo canale.", "Sempre nuove clip di {}.", "{}: altri momenti in diretta su questo canale."),
        say=("PARTE {} SU QUESTO CANALE", "Parte {}: su questo canale, qualche ora dopo la Parte {}.", "{} min dopo")),
    "id": Lang(
        "Indonesian", ("indonesian",),
        words=_w("yang dan di ke dari ini itu aku kamu dia kita kami mereka saya gue gua lu tidak gak nggak enggak ga bukan jangan ada adalah akan sudah udah belum lagi sedang pas saat waktu sampai bikin buat untuk dengan sama karena "
                 "kalau kalo jadi bisa harus mau banget sekali paling semua apa siapa kenapa gimana bagaimana kapan mana main pemain momen lucu ngakak ketawa nangis teriak takut kaget marah menang kalah bilang orang bang terbaik "
                 "terlucu pertama juga saja aja cuma masih kok sih dong deh"),
        bad=(r"anjing", r"bangsat", r"kontol", r"memek", r"ngentot", r"jancok", r"bajingan", r"babi", r"lonte"),
        fillers=_w("em hmm dan tapi jadi, nah, terus, eh,"),
        short={"gaming": ("streamer indonesia momen lucu game", "klip streamer lucu indonesia", "streamer marah main game", "streamer indonesia kaget game horor"),
               "irl": ("streamer indonesia irl lucu", "reaction streamer indonesia", "ngobrol live lucu indonesia", "live jalan jalan lucu indonesia"),
               "comedy": ("streamer indonesia ngakak", "komedi live indonesia", "streamer ketawa terus", "momen paling lucu live indonesia"),
               "talk": ("podcast indonesia lucu", "podcast indonesia cerita", "potongan podcast pengakuan", "podcast indonesia bintang tamu")},
        live={"gaming": ("live streaming game indonesia", "main game live indonesia"), "irl": ("live irl indonesia", "ngobrol live indonesia"), "comedy": ("live lucu indonesia", "komedi live streaming"),
              "talk": ("podcast live indonesia", "talkshow live indonesia")},
        titles=('kalimat biasa: "<streamer> akhirnya tahu siapa yang makan pizzanya"', 'pertanyaan: "<streamer> beneran ngomong gitu?"', 'kutipan asli dengan nama: "<streamer>: <kata yang benar diucapkan>"'),
        about=("Nyawa <streamer> tinggal satu, tapi dia tetap lompat. Semua orang teriak suruh tunggu.", "sunyi setelah jawaban itu 😭"),
        tags=("streamerindonesia", "livestreaming"),
        follow=("dan", "Lebih banyak klip {} di channel ini.", "Selalu ada klip baru {}.", "{}: momen live lainnya di channel ini."),
        say=("BAGIAN {} DI CHANNEL INI", "Bagian {}: di channel ini, beberapa jam setelah Bagian {}.", "{} menit kemudian")),
    "ta": Lang(
        "Tamil", ("tamil",), "TAMIL", "NotoSansTamil-Black.ttf", "\u0b95",
        fillers=_w("ம்ம் hmm அப்புறம்,"),
        short={"gaming": ("tamil gaming funny moments", "tamil streamer funny clips", "free fire tamil funny live", "tamil gamer rage"),
               "irl": ("tamil irl stream funny", "tamil streamer reaction", "tamil live chat funny", "tamil vlog live comedy"),
               "comedy": ("tamil comedy streamer", "tamil live comedy", "tamil streamer laughing", "tamil gaming comedy"),
               "talk": ("tamil podcast clips", "tamil podcast funny", "tamil interview funny moment", "tamil podcast story")},
        live={"gaming": ("tamil gaming live stream", "tamil live gameplay"), "irl": ("tamil irl live", "tamil live chat stream"), "comedy": ("tamil comedy live stream", "tamil funny live"),
              "talk": ("tamil podcast live", "tamil talk show live")},
        titles=('a plain statement: "<streamer> பீட்சாவை சாப்பிட்டது யார்?"', 'a real quote with the name: "<streamer>: <words really said, in Tamil letters>"'),
        about=("<streamer> ஒரே ஒரு உயிருடன் குதிக்கிறார். எல்லோரும் நிற்கச் சொல்கிறார்கள்.", "அந்த பதிலுக்குப் பிறகு அமைதி 😭"),
        tags=("tamil", "tamilstreamer"),
        follow=(",", "{}: இந்த சேனலில் மேலும் கிளிப்கள்."),
        say=("பாகம் {} இந்த சேனலில்", "பாகம் {}: இந்த சேனலில், பாகம் {} வந்த சில மணி நேரம் கழித்து.", "{} நிமிடம் கழித்து")),
    "te": Lang(
        "Telugu", ("telugu",), "TELUGU", "NotoSansTelugu-Black.ttf", "\u0c15",
        fillers=_w("మ్మ్ hmm అంటే, మరి,"),
        short={"gaming": ("telugu gaming funny moments", "telugu streamer funny clips", "free fire telugu funny live", "telugu gamer rage"),
               "irl": ("telugu irl stream funny", "telugu streamer reaction", "telugu live chat funny", "telugu vlog live comedy"),
               "comedy": ("telugu comedy streamer", "telugu live comedy", "telugu streamer laughing", "telugu gaming comedy"),
               "talk": ("telugu podcast clips", "telugu podcast funny", "telugu interview funny moment", "telugu podcast story")},
        live={"gaming": ("telugu gaming live stream", "telugu live gameplay"), "irl": ("telugu irl live", "telugu live chat stream"), "comedy": ("telugu comedy live stream", "telugu funny live"),
              "talk": ("telugu podcast live", "telugu talk show live")},
        titles=('a plain statement: "<streamer> పిజ్జా ఎవరు తిన్నారు?"', 'a real quote with the name: "<streamer>: <words really said, in Telugu letters>"'),
        about=("<streamer> ఒక్క ప్రాణంతో దూకుతున్నాడు. అందరూ ఆగమని అరుస్తున్నారు.", "ఆ సమాధానం తర్వాత నిశ్శబ్దం 😭"),
        tags=("telugu", "telugustreamer"),
        follow=(",", "{}: ఈ ఛానెల్‌లో మరిన్ని క్లిప్స్."),
        say=("పార్ట్ {} ఈ ఛానెల్‌లో", "పార్ట్ {}: ఈ ఛానెల్‌లో, పార్ట్ {} తర్వాత కొన్ని గంటలకు.", "{} నిమిషాల తర్వాత")),
    "pa": Lang(
        "Punjabi", ("punjabi", "english"), "GURMUKHI", "", "",           # heard in Gurmukhi, always written in English letters, like Hinglish: the user decided
        # as people type it in English letters. Without "to", "sun", "ho", "main", "san": they are English or Hindi just as often
        words=_w("da de di dia diyan nu nun te ne vich vicho vichon ch ton nal naal utte thalle mainu menu mennu tenu tainu sanu saanu tuhanu tusi tussi assi asi mera meri mere tera teri tere sada sadi sade saade saadi tuhada tuhadi "
                 "tuhade kithe kitthe kithon kiven kiddan kidda kinna kinne kinni kyon kyu ki kehda kehdi kehde kehnda kehndi kehnde keh hega haiga haigi hain nahi nhi nai hunda hundi hunde karda kardi karde karke kitta kitti kitte "
                 "gaya gayi gye aaja jaa jande janda jandi aunda aundi dekho vekh vekho vekhya dass dasso suno gall gallan banda bande munda munde kudi kudiyan yaar veer veere paji paaji jatt jatta puttar putt bebe bapu chak "
                 "hoya hoye gaye hogi rehi reha rahe sohna vadda vaddi nikka pind hasda hasdi roya sirra ghaint hun phir koi kuj kuch sab sara sari jehda jehdi jehde magar kol hath agge pichhe aje hune chale oye"),
        mix=("hi", "ur"),
        bad=(r"p(?:h|)udd[iua]+", r"ph?udd?i", r"lunn?", r"(?:b|p)h?ai?n ?ch(?:o|u)d", r"p[ae]n ?ch(?:o|u)d", r"m(?:a|aa)d[ae]r ?ch(?:o|u)d", r"kanjr?(?:ar|i)", r"tatti", r"gandu",
             r"ਫੁੱਦ(?:ੀ|ੂ)", r"ਲੰਨ", r"(?:ਭੈਣ|ਪੈਣ|ਪੈਂ) ?ਚੋਦ", r"ਮਾਦਰ ?ਚੋਦ", r"ਕੰਜਰੀ?", r"ਟੱਟੀ", r"ਗਾਂਡੂ"),
        fillers=_w("um uh hmm te oh, fer, phir, matlab, yaani, accha, acha, haan, dekho, ਹੰ ਤੇ ਓ, ਫਿਰ, ਮਤਲਬ, ਯਾਨੀ, ਅੱਛਾ, ਹਾਂ,"),
        short={"gaming": ("punjabi gaming funny moments", "punjabi streamer funny clips", "gta punjabi commentary", "punjabi gamer live funny"),
               "irl": ("punjabi streamer reaction", "punjabi irl live funny", "punjabi live stream clips", "punjabi vlog live funny"),
               "comedy": ("punjabi comedy live", "punjabi roast funny", "punjabi streamer jokes", "punjabi comments reader funny"),
               "talk": ("punjabi podcast shorts", "punjabi podcast funny", "punjabi podcast interview", "punjabi podcast story")},
        live={"gaming": ("punjabi gaming live stream", "punjabi live gameplay"), "irl": ("punjabi irl live stream", "punjabi just chatting live"), "comedy": ("punjabi comedy live stream", "punjabi funny live"),
              "talk": ("punjabi podcast live", "punjabi talk show live")},
        titles=('Punjabi in English letters: "dasso <streamer> ne kinne pizza khaade?", "<streamer> nu pata hi nahi si"', 'Punjabi in English letters: "<streamer> da pizza kisne khaada?"',
                'English: "<streamer> finds out who took the last slice", a real quote with the name: "<streamer>: <words really said>"'),
        about=("<streamer> has one life left and still goes for the jump. The whole room is shouting to wait.", "us jawab ton baad di chup 😭"),
        tags=("punjabi", "punjabistreamer", "punjabiclips"),
        follow=("te", "{} de hor clips is channel te.", "{} de nave clips is channel te."),
        say=("PART {} ISE CHANNEL TE", "Part {}: ise channel te, Part {} ton kujh ghante baad.", "{} min baad")),
}
READY = {k: v for k, v in LANGS.items() if not v.no}
# how a form is called, when its own name says too little
NAMES = {"punjabi": "Punjabi in English letters"}
OF_FORM = {f: k for k in reversed(LANGS) for f in LANGS[k].forms}      # the name of a text -> its language
# languages that are only recognised, to keep them out
_OTHER = (_w("ang ng mga sa na ay hindi ako siya ito yung lang naman kasi po pero"), _w("bir bu ve ne için ile çok da de ama gibi var yok ben sen mi"))
_NATIVE = {v.script: v.font for v in READY.values() if v.font}


# Small words that tell Punjabi from Hindi when speech recognition wrote it in Hindi letters (list from the user's own Punjabi Studio)
_PUNJABI = re.compile("दा|दी|दे|दियां|नू|नूं|तैनू|तैनूं|तेनू|मैनू|मैनूं|मेनू|वे|नी|तों|विच|सी|जदों|होया|कित्ते|कित्थे|असी|तुसी|तुसीं|दस्सो|ऐ")
_HINDI = re.compile("का|की|के|को|से|में|था|थी|थे|मुझे|तुझे|नहीं|और|हूँ|हूं|हैं|है|ने|ये|वो|क्या")


def punjabi_or_hindi(words) -> int:
    """For speech in Hindi letters: above 0 = its small words are Punjabi, below 0 = they are Hindi, 0 = nothing to tell by."""
    ws = [re.sub("[^\u0900-\u0963]", "", unicodedata.normalize("NFC", w)) for w in words]
    return sum(bool(_PUNJABI.fullmatch(w)) for w in ws) - sum(bool(_HINDI.fullmatch(w)) for w in ws)


def script_of(form: str) -> str:
    """The letters a form is written in."""
    return "LATIN" if form in ("hinglish", "punjabi") or form not in OF_FORM else LANGS[OF_FORM[form]].script


def mixed(words, lang: str) -> bool:
    """Is a sentence with much English in it (Spanish in the USA, French in Quebec, Punjabi) still theirs? Two words of their own that are not
    English too, one in seven, and not more words of another language: Spanish and French share "que" and "tu"."""
    ws = [w for t in words for w in letters(t)]
    own = [w for w in ws if len(w) > 1 and w in LANGS[lang].words - LANGS["en"].words or LANGS[lang].script != "LATIN" and unicodedata.name(w[0], "").startswith(LANGS[lang].script)]
    more = max(sum(w in v.words - LANGS["en"].words for w in ws) for k, v in LANGS.items() if k not in (lang, "en"))
    return len(own) >= 2 and len(own) >= 0.15 * len(ws) and len(own) >= more


def font_for(text: str) -> Path | None:
    """The font for letters the Latin fonts do not have; it has the Latin ones too, except the Devanagari one."""
    for c in text:
        if c > "\u08ff" and c.isalpha() and (f := _NATIVE.get(unicodedata.name(c, "").split(" ")[0])):
            return FONTS / f
    return None


def letters(text: str) -> set[str]:
    """The words of a text, small, without hashtags, links and apostrophes. The vowel signs of Indian letters belong to the word."""
    return set(re.findall(r"[^\W\d_](?:[^\W\d_]|[\u0900-\u0963\u0971-\u0dff])*", re.sub(r"[#@]\S+|https?://\S+", " ", str(text or "").lower())))


def hits(text: str) -> dict[str, int]:
    """{language: how many of its words are in the text}, for the languages written in Latin letters."""
    ws = letters(text)
    return {k: len(ws & v.words) for k, v in LANGS.items() if v.words}


# also English, Hindi or a name: alone they prove nothing
_EITHER = _w("non grave genre chum blonde merci mira vale padre sos re malade comme mal algo amigo angst bang cara come comment dice dong dove ella elle encore esta fare gana hier hindi kami kasi kita lagi lang loro main mana moment moments nada para plus pour prima ride sama sans sein sono todo trop vince vivo volta")


def elsewhere(text: str) -> bool:
    """Is a text that looks English really in another language? In a short one a single word tells it, when nothing in it is English or Hindi."""
    from .hinglish import _HINDI, _MAYBE
    ws = {w for w in letters(text) if len(w) > 1}
    most = max(len(ws & f - _EITHER) for f in (*(v.words for k, v in LANGS.items() if v.words and k != "en"), *_OTHER))
    if len(ws) <= 5 and not ws & (LANGS["en"].words | _HINDI | _MAYBE) and any(
            len(w) > 3 and w not in _EITHER and any(w in f for f in (*(v.words for k, v in LANGS.items() if k != "pa"), *_OTHER)) for w in ws):
        return True
    return most >= max(2 if len(ws) < 8 else 3, len(ws & LANGS["en"].words) + 1)


# How chat reacts, beyond the words of Twitch in spikes.HOOK_TABLE: whole words, stretched ones too. Every language counts in every chat,
# (no group with + inside a group with +: "ahahhhhhhh😭" then takes hours and stops the whole program)
# so a word that means something else in another one is not here (kk = okay in Hindi, but kkk is a laugh in Brazil).
_REACT = {
    "laugh": {"all": "(?:h+a+){2,}h*|a+h+a+h[ah]*|(?:h+e+){2,}h*|(?:h+i+){2,}h*|x+d+|l+o+l+|lo+l(?:ol)+|lma+o+|lmfa+o+|rofl", "hi": "(?:ह+ा+)+ह*|hasi+|hansi+|hassi", "es": "(?:j+a+){2,}j*|(?:j+e+){2,}j*|(?:j+i+){2,}j*|a+j+a+j[aj]*",
              "pt": "k{3,}|(?:rs){2,}s?|(?:hua){2,}h?", "fr": "mdr+|ptdr+|xptdr+", "id": "(?:w+k+){2,}w*|awo?k(?:w?o?k)+", "it": "(?:a+h){2,}", "pa": "hassa+|(?:ਹ+ਾ+)+"},
    "shock": {"all": "wha+t+|omg+|omfg|n+o{3,}|bro{3,}", "hi": "ky+a{2,}|arr+e+|ab+e+y*|na+h+i{2,}|क्याा+|अरेे+", "es": "joder|ostia|hostia|qu[eé]{2,}", "pt": "caraca|caralho|mds|eita+|nossa", "fr": "putain|oh?lala+|quoi+", "de": "krass|junge|alter",
              "it": "madonna|oddio", "id": "anjir+|anjay|buset|waduh", "pa": "oye+|hayo+"},
    "hype": {"all": "g{2,}|wo+w+|let'?s ?go+|insane|goat", "hi": "op{2,}|mast|jhakaa?s|shaa?baa?sh|gajab|gazab", "es": "vamos+|crack|grande", "pt": "vamo+|brabo|boa+", "fr": "allez+|incroyable|[ée]norme", "de": "geil|stark", "it": "forza|grande",
             "id": "gacor|mantap+|keren", "pa": "sirra+|ghaint|balle+|chakk?d[eo]|ਬੱਲੇ"},
    "clip": {"all": "clip+(?:ped|this|that)?", "pt": "clipa|clipe", "fr": "clippe[zr]?", "it": "clippa"}}
REACT = {k: re.compile("|".join(v.values()), re.I) for k, v in _REACT.items()}
