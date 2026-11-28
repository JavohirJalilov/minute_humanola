"""Why UseMinute rejects (flags) a recording, in the user's language.

Copied from the camera bot (humanola-report, app/services/reject_reasons.py), which keeps the list: when it
changes there, copy it here again and regenerate the web app's copy. UseMinute's reviewers pick one of a
fixed set of flags per rejected video; the sync stores them in Recording.rejection_reason as UseMinute's
English "Title: description", one per line. REASONS has every flag seen so far, keyed by its title, each
with a plain explanation and a tip in English, Uzbek and Russian. A flag not listed here is shown as
UseMinute wrote it.

The web app has the same list (backend/webapp/reasons.js); regenerate it with
`python -m backend.services.reject_reasons js > backend/webapp/reasons.js` (a test checks they match).
"""

import json
import sys
from dataclasses import dataclass

LANGS = ("en", "uz", "ru")


@dataclass(frozen=True)
class Text:
    title: str
    why: str
    tip: str


# Minute's title (lower case) → (en, uz, ru)
REASONS: dict[str, tuple[Text, Text, Text]] = {
    "incorrect camera setup": (
        Text("Incorrect camera setup",
             "The camera was held in the hand, turned towards the person, fixed on a stand, taken off the head, "
             "or more than one camera was used, so it didn't film from the wearer's own eyes.",
             "Wear the camera on the head, facing forward, and keep it on for the whole task."),
        Text("Kamera noto‘g‘ri o‘rnatilgan",
             "Kamera qo‘lda ushlangan, odamning o‘ziga qaratilgan, moslamaga mahkamlangan, boshdan yechib olingan "
             "yoki bir nechta kamera ishlatilgan, ya’ni kiygan odamning ko‘zi bilan suratga olinmagan.",
             "Kamerani boshga kiying, oldinga qarating va ish tugaguncha yechmang."),
        Text("Неправильная установка камеры",
             "Камеру держали в руке, направили на самого человека, закрепили на подставке, сняли с головы "
             "или использовали несколько камер, то есть съёмка шла не глазами того, кто её носит.",
             "Наденьте камеру на голову, направьте вперёд и не снимайте до конца задания."),
    ),
    "user's face visible": (
        Text("Face visible",
             "Because of the camera angle a quarter or more of the wearer's face is in the video.",
             "Point the camera at the hands and the work, not at the face."),
        Text("Yuz ko‘rinib qolgan",
             "Kamera burchagi tufayli videoda kiygan odam yuzining to‘rtdan bir qismi yoki undan ko‘prog‘i ko‘rinadi.",
             "Kamerani yuzga emas, qo‘llar va ishga qarating."),
        Text("Видно лицо",
             "Из-за угла камеры в кадре видна четверть лица того, кто её носит, или больше.",
             "Направляйте камеру на руки и работу, а не на лицо."),
    ),
    "not following task selected": (
        Text("Not the selected task",
             "The person isn't doing what the selected task describes, or is clearly in a different place than "
             "the task says.",
             "Pick the task in the app that matches the work actually being done."),
        Text("Tanlangan vazifa bajarilmagan",
             "Odam tanlangan vazifada yozilgan ishni qilmayapti yoki vazifada aytilgan joyda emasligi aniq ko‘rinadi.",
             "Ilovada haqiqatda qilinayotgan ishga mos vazifani tanlang."),
        Text("Не то задание",
             "Человек делает не то, что описано в выбранном задании, или явно находится не там, где указано в задании.",
             "Выбирайте в приложении задание, которое соответствует реальной работе."),
    ),
    "camera image": (
        Text("Camera covered",
             "Something covered the camera fully or in part.",
             "Make sure nothing covers the lens: hair, a cap, clothes, a hand or dirt."),
        Text("Kamera to‘silgan",
             "Kamerani biror narsa to‘liq yoki qisman to‘sib qo‘ygan.",
             "Linzani hech narsa to‘smasin: soch, kepka, kiyim, qo‘l yoki kir."),
        Text("Камера закрыта",
             "Что-то полностью или частично закрывало камеру.",
             "Следите, чтобы объектив ничего не закрывало: волосы, кепка, одежда, рука или грязь."),
    ),
    "critical issue": (
        Text("Critical issue",
             "A screen recording or a video uploaded again, the same movements repeated, very slow movement or "
             "standing idle, work with no clear purpose, a task staged for the camera, or a task that doesn't apply.",
             "Record real work at a normal pace, without pauses, repeats or acting."),
        Text("Jiddiy muammo",
             "Ekran yozuvi yoki qayta yuklangan video, bir xil harakatlarni takrorlash, juda sekin harakat yoki "
             "bekor turish, maqsadi noaniq ish, kamera uchun o‘ynab ko‘rsatilgan yoki mos kelmaydigan vazifa.",
             "Haqiqiy ishni odatdagi tezlikda, to‘xtamasdan, takrorlamasdan va o‘ynamasdan yozib oling."),
        Text("Критическая проблема",
             "Запись экрана или повторно загруженное видео, повторяющиеся движения, очень медленные движения или "
             "простой, работа без понятной цели, задание, разыгранное на камеру, или неподходящее задание.",
             "Снимайте настоящую работу в обычном темпе, без пауз, повторов и игры на камеру."),
    ),
    "inauthentic task execution": (
        Text("Not real work",
             "A screen recording, work with no clear purpose, a task staged for the camera, very slow movement, "
             "standing idle, using a phone for something unrelated, the same movements repeated, or a task that "
             "doesn't apply.",
             "Record real work at a normal pace, without pauses, repeats or acting."),
        Text("Haqiqiy ish emas",
             "Ekran yozuvi, maqsadi noaniq ish, kamera uchun o‘ynab ko‘rsatilgan vazifa, juda sekin harakat, bekor "
             "turish, ishga aloqasiz telefon ishlatish, bir xil harakatlarni takrorlash yoki mos kelmaydigan vazifa.",
             "Haqiqiy ishni odatdagi tezlikda, to‘xtamasdan, takrorlamasdan va o‘ynamasdan yozib oling."),
        Text("Ненастоящая работа",
             "Запись экрана, работа без понятной цели, задание, разыгранное на камеру, очень медленные движения, "
             "простой, телефон по делам, не связанным с заданием, повторяющиеся движения или неподходящее задание.",
             "Снимайте настоящую работу в обычном темпе, без пауз, повторов и игры на камеру."),
    ),
    "chest / neck camera": (
        Text("Camera on the chest or neck",
             "The camera was worn at the neck or lower.",
             "Wear the camera on the head."),
        Text("Kamera ko‘krak yoki bo‘yinda",
             "Kamera bo‘yin balandligida yoki undan pastda taqilgan.",
             "Kamerani boshga kiying."),
        Text("Камера на груди или шее",
             "Камеру носили на уровне шеи или ниже.",
             "Надевайте камеру на голову."),
    ),
    "zombie hands": (
        Text("Raised hands",
             "The hands were held up unnaturally while walking.",
             "Walk with the hands down as usual; don't raise them into the picture."),
        Text("Ko‘tarilgan qo‘llar",
             "Yurganda qo‘llar g‘ayritabiiy ravishda ko‘tarib turilgan.",
             "Yurganda qo‘llarni odatdagidek pastda tuting, kadrga ko‘tarmang."),
        Text("Поднятые руки",
             "При ходьбе руки были неестественно подняты.",
             "При ходьбе держите руки внизу, как обычно; не поднимайте их в кадр."),
    ),
    "content policy violation": (
        Text("Content not allowed",
             "The video shows something that isn't allowed: nudity, violence or harassment, a child as the main "
             "subject, or private details (payment cards, ID documents, medical details, passwords or PINs).",
             "Keep such things out of the picture."),
        Text("Ruxsat etilmagan tasvir",
             "Videoda ruxsat etilmagan narsa bor: yalang‘ochlik, zo‘ravonlik yoki haqorat, asosiy qahramon bola, "
             "yoki shaxsiy ma’lumot (to‘lov kartasi, hujjatlar, tibbiy ma’lumot, parol yoki PIN-kod).",
             "Bunday narsalar kadrga tushmasin."),
        Text("Недопустимое содержание",
             "В видео есть то, что запрещено: нагота, насилие или оскорбления, ребёнок в центре внимания "
             "или личные данные (платёжные карты, документы, медицинские сведения, пароли или PIN-коды).",
             "Не допускайте такого в кадре."),
    ),
}


@dataclass(frozen=True)
class Reason:
    key: str | None  # REASONS key, None for a flag not in the list
    original: str  # Minute's own words

    def text(self, lang: str | None) -> Text:
        if self.key is None:
            title, _, why = self.original.partition(":")
            return Text(title.strip(), why.strip(), "")
        return REASONS[self.key][LANGS.index(lang) if lang in LANGS else 0]


def parse(flag_reason: str | None) -> list[Reason]:
    """MinuteSession.flag_reason → its reasons, each once. A line starting with "•" goes on with the one
    before it (Minute's content policy lists its points on separate lines)."""
    lines: list[str] = []
    for line in (flag_reason or "").split("\n"):
        line = line.strip()
        if not line:
            continue
        if line.startswith("•") and lines:
            lines[-1] += " " + line
        else:
            lines.append(line)
    out: list[Reason] = []
    for line in lines:
        title = line.split(":", 1)[0].strip().casefold()
        r = Reason(title if title in REASONS else None, line)
        if r.key is None or all(x.key != r.key for x in out):
            out.append(r)
    return out


def js() -> str:
    """The web app's copy, backend/webapp/reasons.js: title → [[en title, why, tip], [uz …], [ru …]]."""
    data = {k: [[t.title, t.why, t.tip] for t in v] for k, v in REASONS.items()}
    return ("/* Generated by python -m backend.services.reject_reasons js (source backend/services/reject_reasons.py).\n"
            "   UseMinute's rejection reasons in English, Uzbek and Russian. Don't edit by hand. */\n"
            "window.REJECT_REASONS = " + json.dumps(data, ensure_ascii=False, indent=2) + ";\n")


if __name__ == "__main__":
    if sys.argv[1:] == ["js"]:
        sys.stdout.write(js())
    else:
        sys.exit("usage: python -m backend.services.reject_reasons js")
