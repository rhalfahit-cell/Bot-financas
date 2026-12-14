# Bot financeiro no WhatsApp — passo a passo

O bot usa **Twilio** (WhatsApp) + **Python/Flask**. O previsto de 2027 da sua folha já vem carregado.

## 1. Testar no computador (opcional)
```
pip install -r requirements.txt
python app.py
```
O bot sobe em http://localhost:5000.

## 2. Colocar na internet (grátis para começar)
Opção mais fácil: **Render.com** ou **PythonAnywhere**.

**Render:**
1. Crie uma conta e um repositório no GitHub com estes arquivos.
2. No Render: *New → Web Service* → escolha o repositório.
3. Build command: `pip install -r requirements.txt`
4. Start command: `gunicorn app:app`
5. Em *Environment*, crie:
   - `ALLOWED_NUMBERS` = `whatsapp:+55DDDNUMERO` (seu número, só você poderá usar)
   - `DB_PATH` = `/var/data/financas.db` (e adicione um *Disk* montado em `/var/data`, senão os dados somem a cada reinício)
6. Copie a URL pública (ex.: `https://meu-bot.onrender.com`).

## 3. Ligar no WhatsApp via Twilio
1. Crie conta em twilio.com.
2. Vá em *Messaging → Try it out → Send a WhatsApp message* (Sandbox).
3. No seu WhatsApp, mande para o número do sandbox o código `join ...` que aparece lá.
4. Em *Sandbox settings*, no campo **When a message comes in**, coloque:
   `https://SUA-URL/whatsapp` (método **POST**) e salve.
5. Mande `ajuda` no WhatsApp. Pronto.

> O sandbox é para teste e precisa reconectar com `join` de tempos em tempos. Para uso definitivo, registre um número próprio como *WhatsApp Sender* no Twilio (precisa de um número dedicado e aprovação da Meta).

## 4. Como usar
| Você manda | O bot faz |
|---|---|
| `paguei nu 370,91` | Baixa a conta do mês atual e diz se quitou ou quanto falta |
| `paguei bb 548,06 jan` | Idem, para um mês específico |
| `recebi 200 espécie` | Lança entrada em dinheiro |
| `extra 50 bico` | Lança renda extra |
| `gastei 35 mercado` | Despesa avulsa (fora do previsto) |
| `resumo` / `resumo mar` | Mostra previsto, pago, falta e saldo |
| `falta` | Lista o que ainda falta pagar |
| `historico` | Últimos 10 lançamentos |
| `desfazer` | Apaga o último lançamento |

Siglas: NU Nubank, MP Mercado Pago, MA Manutenção do aparelho, NE Neon, BB Banco do Brasil, EM Empréstimo, FA Faculdade.

## 5. Ajustes
- Valores previstos: edite `PREVISTO_INICIAL` no `app.py` **antes da primeira execução** (depois de criado, o banco guarda os valores).
- Março/NU: a folha estava pouco legível; usei **227,35**, que fecha com o total de 1.239,06. Confira.
- Para novas siglas, acrescente em `SIGLAS` e `APELIDOS`.
