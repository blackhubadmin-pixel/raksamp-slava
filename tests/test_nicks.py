import sys, pathlib
from tempfile import TemporaryDirectory
from unittest.mock import patch
sys.path.insert(0, str(pathlib.Path(__file__).resolve().parents[1]))
from helpers import check, summary
import main
import rakbot

# parse_nick_lines: формат Name_Surname, длина ≤ 32, дубли, порядок
nicks, bad = main.parse_nick_lines("Ivan_Ivanov\nPetr_Petrov\nIvan_Ivanov")
check("nicks parsed", nicks == ["Ivan_Ivanov", "Petr_Petrov"] and bad is None, (nicks, bad))

nicks, bad = main.parse_nick_lines("Destructiv_Destructiv\nMaria_Smirnova")
check("long Name_Surname ok", nicks == ["Destructiv_Destructiv", "Maria_Smirnova"] and bad is None, (nicks, bad))

nicks, bad = main.parse_nick_lines("Aaaaaaaaaaaaaaaaaaaaa_Bbbbbbbbbb")
check("32-char nick ok", nicks == ["Aaaaaaaaaaaaaaaaaaaaa_Bbbbbbbbbb"] and bad is None, (nicks, bad))

nicks, bad = main.parse_nick_lines("Aaaaaaaaaaaaaaaaaaaaa_Bbbbbbbbbbb")
check("33-char nick rejected", nicks == [] and bad == "Aaaaaaaaaaaaaaaaaaaaa_Bbbbbbbbbbb", (nicks, bad))

nicks, bad = main.parse_nick_lines("Aaa_Bbb_Ccc")
check("multi-underscore rejected", nicks == [] and bad == "Aaa_Bbb_Ccc", (nicks, bad))

nicks, bad = main.parse_nick_lines("Ivan_Ivanov\nBadNick\nPetr_Petrov")
check("bad token reported", nicks == [] and bad == "BadNick", (nicks, bad))

nicks, bad = main.parse_nick_lines("Ivan_Ivanov\n\n  \nPetr_Petrov")
check("blank lines skipped", nicks == ["Ivan_Ivanov", "Petr_Petrov"] and bad is None, (nicks, bad))

nicks, bad = main.parse_nick_lines("ivan_ivanov\nIvan_Ivanov")
check("dedupe casefold", nicks == ["ivan_ivanov"] and bad is None, (nicks, bad))

# nick_tokens: JSON-список, JSON-объект со списком, маппинг {ник: что-то}, plain text
check("json list", main.nick_tokens('["A_B", "C_D"]') == ["A_B", "C_D"],
      main.nick_tokens('["A_B", "C_D"]'))
check("json dict with list", main.nick_tokens('{"nicks": ["A_B", "C_D"]}') == ["A_B", "C_D"],
      main.nick_tokens('{"nicks": ["A_B", "C_D"]}'))
check("json nick mapping", main.nick_tokens('{"A_B": 1, "C_D": {"x": 2}}') == ["A_B", "C_D"],
      main.nick_tokens('{"A_B": 1, "C_D": {"x": 2}}'))
check("plain text split", main.nick_tokens("A_B\n\nC_D") == ["A_B", "C_D"], main.nick_tokens("A_B\n\nC_D"))
check("json strings inside", main.nick_tokens('{"list": ["A_B C_D"]}') == ["A_B", "C_D"],
      main.nick_tokens('{"list": ["A_B C_D"]}'))

with TemporaryDirectory() as folder, patch.object(rakbot, "DATA", pathlib.Path(folder)):
    with patch.object(rakbot, "_random_surname", side_effect=["Bakov", "Debin", "Gokuk"]), \
            patch.object(rakbot.secrets, "choice", return_value="Ivan"):
        existing = rakbot.profile_path("127.0.0.1", 5125, "Ivan_Debin")
        existing.parent.mkdir(parents=True)
        existing.touch()
        nick = rakbot.random_nick("127.0.0.1", 5125, {"ivan_bakov"})
        check("generated name skips reserved nick and existing profile", nick == "Ivan_Gokuk", nick)

    nicks = set()
    for _ in range(500):
        nick = rakbot.random_nick("127.0.0.1", 5125, nicks)
        nicks.add(nick.casefold())
        assert len(nick) <= 20 and main.parse_nick_lines(nick) == ([nick], None), nick
    check("generated batch has 500 valid unique names", len(nicks) == 500)

summary()
