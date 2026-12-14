"""
Bot de WhatsApp para controle financeiro.
Flask + SQLite + webhook do Twilio (WhatsApp).

Comandos (exemplos):
  paguei nu 370,91            -> paga uma conta do previsto (mês atual)
  paguei bb 548,06 jan        -> paga a conta de um mês específico
  recebi 200 espécie          -> entrada de dinheiro
  extra 50 bico do sábado     -> renda extra
  gastei 35 mercado           -> despesa avulsa (fora do previsto)
  resumo / resumo mar         -> mostra o mês
  falta                       -> o que ainda falta pagar no mês
  historico                   -> últimos lançamentos
  desfazer                    -> apaga o último lançamento
  ajuda                       -> lista de comandos
"""
import os
import re
import sqlite3
import datetime as dt
from zoneinfo import ZoneInfo
from xml.sax.saxutils import escape

from flask import Flask, request, Response

DB_PATH = os.environ.get("DB_PATH", "financas.db")
ALLOWED = {n.strip() for n in os.environ.get("ALLOWED_NUMBERS", "").split(",") if n.strip()}
TELEGRAM_TOKEN = os.environ.get("TELEGRAM_TOKEN", "")
ALLOWED_TELEGRAM = {n.strip() for n in os.environ.get("ALLOWED_TELEGRAM_IDS", "").split(",") if n.strip()}
TZ = ZoneInfo("America/Sao_Paulo")
ANO_PADRAO = 2027

# ---------------------------------------------------------------- siglas
SIGLAS = {
    "NU": "Nubank",
    "MP": "Mercado Pago",
    "MA": "Manutenção do aparelho",
    "NE": "Neon",
    "BB": "Banco do Brasil",
    "EM": "Empréstimo",
    "FA": "Faculdade",
}
APELIDOS = {
    "nu": "NU", "neu": "NU", "nubank": "NU",
    "mp": "MP", "mercadopago": "MP",
    "ma": "MA", "manutencao": "MA", "manutenção": "MA", "aparelho": "MA",
    "ne": "NE", "neon": "NE",
    "bb": "BB", "bancodobrasil": "BB",
    "em": "EM", "emprestimo": "EM", "empréstimo": "EM",
    "fa": "FA", "faculdade": "FA",
}
MESES = {"jan": 1, "fev": 2, "mar": 3, "abr": 4, "mai": 5, "jun": 6,
         "jul": 7, "ago": 8, "set": 9, "out": 10, "nov": 11, "dez": 12}
NOMES_MES = ["", "jan", "fev", "mar", "abr", "mai", "jun",
             "jul", "ago", "set", "out", "nov", "dez"]

# ---------------------------------------------------------------- previsto 2027
# Conferido com a folha. Mar/NU: o número está pouco legível; usei 227,35
# porque fecha com o total da folha (1.239,06). Corrija com "previsto" se precisar.
PREVISTO_INICIAL = {
    "2027-01": {"NU": 370.91, "MP": 56.33, "MA": 140.00, "NE": 395.94, "BB": 548.06},
    "2027-02": {"BB": 358.06, "EM": 507.58, "NU": 299.41, "MP": 40.83,
                "MA": 140.00, "FA": 247.20, "NE": 199.49},
    "2027-03": {"MP": 40.83, "MA": 140.00, "FA": 247.20, "EM": 507.58,
                "NU": 227.35, "BB": 76.10},
    "2027-04": {"BB": 76.10, "EM": 507.58, "NU": 102.97, "MA": 140.00,
                "MP": 40.83, "FA": 247.20},
    "2027-05": {"NU": 102.97, "EM": 507.58, "MP": 40.83, "MA": 140.00, "FA": 247.20},
    "2027-06": {"MP": 40.83, "MA": 140.00, "FA": 247.20, "EM": 507.58},
    "2027-07": {"MP": 40.83, "EM": 507.58, "MA": 140.00, "FA": 247.20},
    "2027-08": {"EM": 507.58, "MA": 140.00, "FA": 247.20},
    "2027-09": {"EM": 507.58, "MA": 140.00, "FA": 247.20},
    "2027-10": {"EM": 507.58},
    "2027-11": {"EM": 507.58},
    "2027-12": {"EM": 507.58},
}


# ---------------------------------------------------------------- banco
def db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    return con


def init_db():
    with db() as con:
        con.execute("""CREATE TABLE IF NOT EXISTS previsto(
            mes TEXT, sigla TEXT, valor REAL, PRIMARY KEY(mes, sigla))""")
        con.execute("""CREATE TABLE IF NOT EXISTS lancamentos(
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            criado_em TEXT, phone TEXT, mes TEXT,
            tipo TEXT,            -- pago | avulso | entrada | extra
            sigla TEXT, valor REAL, nota TEXT)""")
        if con.execute("SELECT COUNT(*) FROM previsto").fetchone()[0] == 0:
            for mes, itens in PREVISTO_INICIAL.items():
                for sigla, valor in itens.items():
                    con.execute("INSERT INTO previsto VALUES (?,?,?)", (mes, sigla, valor))


# ---------------------------------------------------------------- utilidades
def brl(v):
    s = f"{v:,.2f}"
    return "R$ " + s.replace(",", "X").replace(".", ",").replace("X", ".")


def parse_valor(tok):
    t = tok.lower().replace("r$", "").strip()
    if not re.fullmatch(r"[\d.,]+", t) or not re.search(r"\d", t):
        return None
    if "," in t:
        t = t.replace(".", "").replace(",", ".")
    elif re.fullmatch(r"\d{1,3}(\.\d{3})+", t):
        t = t.replace(".", "")
    try:
        return round(float(t), 2)
    except ValueError:
        return None


def mes_atual():
    hoje = dt.datetime.now(TZ)
    return f"{hoje.year}-{hoje.month:02d}"


def rotulo_mes(chave):
    ano, m = chave.split("-")
    return f"{NOMES_MES[int(m)]}/{ano}"


def interpretar(tokens, usar_sigla=True):
    """Separa sigla, valor, mês e nota dos tokens da mensagem."""
    sigla = valor = mes = None
    ano = None
    nota = []
    for tok in tokens:
        low = tok.lower().strip(".,;:")
        if usar_sigla and sigla is None and low in APELIDOS:
            sigla = APELIDOS[low]
        elif mes is None and low[:3] in MESES and len(low) <= 9 and low.isalpha() \
                and low not in APELIDOS and low not in ("marmita", "marcio"):
            mes = MESES[low[:3]]
        elif re.fullmatch(r"20\d\d", low):
            ano = int(low)
        elif valor is None and parse_valor(tok) is not None:
            valor = parse_valor(tok)
        else:
            nota.append(tok)
    if mes is None:
        chave = mes_atual()
    else:
        chave = f"{ano or ANO_PADRAO}-{mes:02d}"
    return sigla, valor, chave, " ".join(nota)


def pago_por_sigla(con, mes):
    rows = con.execute(
        "SELECT sigla, SUM(valor) s FROM lancamentos WHERE mes=? AND tipo='pago' GROUP BY sigla",
        (mes,)).fetchall()
    return {r["sigla"]: r["s"] for r in rows}


def salvar(con, phone, mes, tipo, sigla, valor, nota):
    con.execute(
        "INSERT INTO lancamentos(criado_em, phone, mes, tipo, sigla, valor, nota) VALUES (?,?,?,?,?,?,?)",
        (dt.datetime.now(TZ).isoformat(timespec="seconds"), phone, mes, tipo, sigla, valor, nota))


# ---------------------------------------------------------------- comandos
AJUDA = (
    "🤖 *Como falar comigo*\n\n"
    "💳 *Pagar conta do previsto*\n"
    "paguei nu 370,91\n"
    "paguei bb 548,06 jan  (mês específico)\n\n"
    "💵 *Entrou dinheiro*\n"
    "recebi 200 espécie\n"
    "extra 50 bico do sábado\n\n"
    "🛒 *Gasto avulso*\n"
    "gastei 35 mercado\n\n"
    "📊 *Consultas*\n"
    "resumo  |  resumo mar\n"
    "falta  (o que falta pagar)\n"
    "historico\n"
    "desfazer  (apaga o último)\n\n"
    "*Siglas:* " + ", ".join(f"{k}={v}" for k, v in SIGLAS.items())
)


def cmd_paguei(con, phone, tokens):
    sigla, valor, mes, nota = interpretar(tokens)
    if sigla is None or valor is None:
        return "Não entendi 🤔\nExemplo: *paguei nu 370,91*\nSiglas: " + ", ".join(SIGLAS)
    salvar(con, phone, mes, "pago", sigla, valor, nota)
    prev = con.execute("SELECT valor FROM previsto WHERE mes=? AND sigla=?", (mes, sigla)).fetchone()
    total_pago = pago_por_sigla(con, mes).get(sigla, 0)
    msg = f"✅ Pago: {SIGLAS[sigla]} {brl(valor)} ({rotulo_mes(mes)})\n"
    if prev is None:
        msg += "ℹ️ Essa conta não estava no previsto deste mês."
    else:
        dif = round(prev["valor"] - total_pago, 2)
        if dif > 0:
            msg += f"Previsto {brl(prev['valor'])} → ainda faltam {brl(dif)}."
        elif dif == 0:
            msg += "Previsto quitado 🎉"
        else:
            msg += f"⚠️ Passou {brl(-dif)} do previsto ({brl(prev['valor'])})."
    return msg


def cmd_entrada(con, phone, tokens, tipo):
    _, valor, mes, nota = interpretar(tokens, usar_sigla=False)
    if valor is None:
        return f"Não entendi 🤔\nExemplo: *{'recebi' if tipo == 'entrada' else 'extra'} 200 espécie*"
    salvar(con, phone, mes, tipo, None, valor, nota)
    nome = "Entrada" if tipo == "entrada" else "Extra"
    msg = f"💵 {nome}: {brl(valor)}"
    if nota:
        msg += f" ({nota})"
    return msg + f" em {rotulo_mes(mes)}.\n" + saldo_linha(con, mes)


def cmd_gastei(con, phone, tokens):
    _, valor, mes, nota = interpretar(tokens, usar_sigla=False)
    if valor is None:
        return "Não entendi 🤔\nExemplo: *gastei 35 mercado*"
    salvar(con, phone, mes, "avulso", None, valor, nota)
    msg = f"🛒 Gasto avulso: {brl(valor)}"
    if nota:
        msg += f" ({nota})"
    return msg + f" em {rotulo_mes(mes)}.\n" + saldo_linha(con, mes)


def totais(con, mes):
    prev = {r["sigla"]: r["valor"] for r in
            con.execute("SELECT sigla, valor FROM previsto WHERE mes=?", (mes,))}
    pago = pago_por_sigla(con, mes)
    def soma(tipo):
        return con.execute("SELECT COALESCE(SUM(valor),0) FROM lancamentos WHERE mes=? AND tipo=?",
                           (mes, tipo)).fetchone()[0]
    return prev, pago, soma("avulso"), soma("entrada"), soma("extra")


def saldo_linha(con, mes):
    prev, pago, avulso, entrada, extra = totais(con, mes)
    saldo = entrada + extra - sum(pago.values()) - avulso
    return f"Saldo de {rotulo_mes(mes)}: {brl(saldo)}"


def cmd_resumo(con, tokens):
    _, _, mes, _ = interpretar(tokens)
    prev, pago, avulso, entrada, extra = totais(con, mes)
    linhas = [f"📊 *{rotulo_mes(mes)}*"]
    siglas = list(prev) + [s for s in pago if s not in prev]
    for s in siglas:
        p, g = prev.get(s), pago.get(s, 0)
        if p is None:
            linhas.append(f"➕ {SIGLAS[s]}: pago {brl(g)} (fora do previsto)")
        elif g >= p - 0.005:
            linhas.append(f"✅ {SIGLAS[s]}: {brl(g)} / {brl(p)}")
        else:
            linhas.append(f"⏳ {SIGLAS[s]}: {brl(g)} / {brl(p)}")
    total_prev = sum(prev.values())
    total_pago = sum(pago.values())
    linhas += [
        "",
        f"Previsto: {brl(total_prev)}",
        f"Pago (contas): {brl(total_pago)}",
        f"Falta pagar: {brl(max(total_prev - sum(min(pago.get(s, 0), v) for s, v in prev.items()), 0))}",
        f"Gastos avulsos: {brl(avulso)}",
        f"Entradas: {brl(entrada)}  |  Extras: {brl(extra)}",
        f"💰 *Saldo: {brl(entrada + extra - total_pago - avulso)}*",
    ]
    return "\n".join(linhas)


def cmd_falta(con, tokens):
    _, _, mes, _ = interpretar(tokens)
    prev, pago, *_ = totais(con, mes)
    pend = [(s, round(v - pago.get(s, 0), 2)) for s, v in prev.items() if v - pago.get(s, 0) > 0.005]
    if not prev:
        return f"Não há previsto cadastrado para {rotulo_mes(mes)}."
    if not pend:
        return f"🎉 Tudo pago em {rotulo_mes(mes)}!"
    linhas = [f"⏳ *Falta pagar em {rotulo_mes(mes)}*"]
    linhas += [f"• {SIGLAS[s]}: {brl(v)}" for s, v in pend]
    linhas.append(f"Total: {brl(sum(v for _, v in pend))}")
    return "\n".join(linhas)


def cmd_historico(con, phone):
    rows = con.execute("SELECT * FROM lancamentos WHERE phone=? ORDER BY id DESC LIMIT 10", (phone,)).fetchall()
    if not rows:
        return "Nenhum lançamento ainda."
    icones = {"pago": "💳", "avulso": "🛒", "entrada": "💵", "extra": "✨"}
    linhas = ["🧾 *Últimos lançamentos*"]
    for r in rows:
        nome = SIGLAS.get(r["sigla"], "") if r["sigla"] else (r["nota"] or r["tipo"])
        linhas.append(f"{icones[r['tipo']]} {rotulo_mes(r['mes'])} • {nome} • {brl(r['valor'])}")
    return "\n".join(linhas)


def cmd_desfazer(con, phone):
    r = con.execute("SELECT * FROM lancamentos WHERE phone=? ORDER BY id DESC LIMIT 1", (phone,)).fetchone()
    if not r:
        return "Não há nada para desfazer."
    con.execute("DELETE FROM lancamentos WHERE id=?", (r["id"],))
    nome = SIGLAS.get(r["sigla"], r["nota"] or r["tipo"])
    return f"↩️ Apagado: {nome} {brl(r['valor'])} ({rotulo_mes(r['mes'])})."


def handle(phone, texto):
    init_db()
    tokens = texto.strip().split()
    if not tokens:
        return AJUDA
    cmd, resto = tokens[0].lower().strip("!.,"), tokens[1:]
    with db() as con:
        if cmd in ("paguei", "pago", "pagar", "pg"):
            return cmd_paguei(con, phone, resto)
        if cmd in ("recebi", "entrada", "receber"):
            return cmd_entrada(con, phone, resto, "entrada")
        if cmd in ("extra", "renda"):
            return cmd_entrada(con, phone, resto, "extra")
        if cmd in ("gastei", "gasto", "despesa"):
            return cmd_gastei(con, phone, resto)
        if cmd in ("resumo", "saldo", "mes", "mês"):
            return cmd_resumo(con, resto)
        if cmd in ("falta", "faltam", "pendentes"):
            return cmd_falta(con, resto)
        if cmd in ("historico", "histórico", "ultimos", "últimos"):
            return cmd_historico(con, phone)
        if cmd in ("desfazer", "apagar", "voltar"):
            return cmd_desfazer(con, phone)
    return AJUDA


# ---------------------------------------------------------------- webhook
app = Flask(__name__)


@app.get("/")
def saude():
    return "Bot financeiro no ar ✅"


@app.post("/whatsapp")
def whatsapp():
    phone = request.form.get("From", "")
    body = request.form.get("Body", "")
    if ALLOWED and phone not in ALLOWED:
        resposta = "Número não autorizado."
    else:
        resposta = handle(phone, body)
    xml = f'<?xml version="1.0" encoding="UTF-8"?><Response><Message>{escape(resposta)}</Message></Response>'
    return Response(xml, mimetype="application/xml")


@app.post("/telegram/<token>")
def telegram(token):
    """Webhook do Telegram. O token na URL impede que estranhos usem o endereço."""
    if not TELEGRAM_TOKEN or token != TELEGRAM_TOKEN:
        return Response("not found", status=404)
    update = request.get_json(silent=True) or {}
    msg = update.get("message") or update.get("edited_message")
    if not msg or "text" not in msg:
        return {"ok": True}
    chat_id = msg["chat"]["id"]
    texto = msg["text"].strip()
    if texto.lower() in ("/start", "start"):
        resposta = "Olá! 👋 Sou seu bot financeiro.\n\n" + AJUDA
    elif texto.lower() in ("meuid", "/meuid"):
        resposta = f"Seu ID do Telegram é: {chat_id}"
    elif ALLOWED_TELEGRAM and str(chat_id) not in ALLOWED_TELEGRAM:
        resposta = "Acesso não autorizado."
    else:
        resposta = handle(f"telegram:{chat_id}", texto.lstrip("/"))
    resposta = resposta.replace("*", "")  # Telegram: texto simples, sem asteriscos
    return {"method": "sendMessage", "chat_id": chat_id, "text": resposta}


if __name__ == "__main__":
    init_db()
    app.run(host="0.0.0.0", port=int(os.environ.get("PORT", 5000)))
