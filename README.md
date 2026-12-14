# Bot de Análise de Futebol para Telegram

Bot em Python que consulta uma API de futebol, aplica **critérios estatísticos configuráveis** e envia alertas no Telegram, em dois modos: **pré-jogo** e **ao vivo**. Ele reporta dados observados e nunca garante resultados.

> **Status de verificação:** > **Status de verificação:** os testes automatizados (29, com dados fictícios) passaram para a lógica de análise, banco, notificações, agendamento e cliente da API. O sistema também foi validado em **ambiente real** com a API-Football v3 e Telegram (veja os resultados e prints na **seção 5**). Em caso de dúvidas na configuração inicial, consulte a **seção 8**.

## 1. Arquitetura

```
bot.py                  ponto de entrada (monta tudo e inicia)
config.py               lê o .env
api/base.py             interface FootballProvider (trocar de provedor = implementar esta classe)
api/football_api.py     implementação API-Football v3 (limite diário, retentativas, tratamento de erros)
analysis/statistics.py  motor de regras (condições E), valida campos, separa dado ausente de zero
database/storage.py     SQLite: usuários, preferências, regras, histórico, antiduplicidade
notifications/notifier.py  formata mensagens e envia sem duplicar
scheduler/tasks.py      ciclos ao vivo e pré-jogo (JobQueue do python-telegram-bot, baseado em APScheduler)
handlers/commands.py    comandos do Telegram
rules.json              regras globais iniciais (copiadas para o banco na 1ª execução)
tests/                  testes com dados fictícios
```

Decisões: o agendamento usa o `JobQueue` do python-telegram-bot (já é APScheduler por baixo), evitando uma dependência extra. O transporte HTTP é injetável, o que permite testar sem internet. Estatísticas observadas (API) e histórico (média dos últimos jogos) ficam separados nas mensagens.

Dependências: `python-telegram-bot[job-queue]` (Telegram + agendador), `httpx` (HTTP assíncrono), `python-dotenv` (.env), `pytest` (opcional, testes). SQLite, logging, asyncio e zoneinfo são da biblioteca padrão. Não usei pandas/numpy porque a análise é simples e não precisa deles.

## 2. Instalação

1. **Python 3.12** (python.org; no Windows marque "Add Python to PATH").
2. Na pasta do projeto:
   ```
   python -m venv .venv
   source .venv/bin/activate        # Windows: .venv\Scripts\activate
   pip install -r requirements.txt
   ```
3. **Criar o bot:** no Telegram, converse com `@BotFather` → `/newbot` → escolha nome e usuário (termina em `bot`) → copie o **token**.
4. **Chave da API:** crie conta em api-football.com (ou dashboard.api-football.com), copie a chave (API key) e anote o limite diário do seu plano.
5. `cp .env.example .env` e preencha `TELEGRAM_BOT_TOKEN`, `FOOTBALL_API_KEY`, `API_DAILY_LIMIT` (igual ao seu plano). Para descobrir seu ID do Telegram use `@userinfobot` e coloque em `ADMIN_IDS` (e em `ALLOWED_CHAT_IDS` se quiser bot privado).
6. Executar: `python bot.py`

## 3. Testar

Testes automatizados: `python -m unittest discover -s tests -t . -v` (ou `pytest`).

Roteiro manual no Telegram: `/start`, `/help`, `/status`, `/jogos`, `/analisar <id>`, `/config`, `/config live off`, `/pausar`, `/retomar`, `/historico`, `/regras`, `/sobre`.

## 4. Comandos

| Comando | Função |
|---|---|
| /start, /help, /sobre | apresentação, ajuda, fonte e limitações |
| /status | funcionamento, última atualização, requisições usadas hoje |
| /jogos | jogos de hoje com ID |
| /analisar ID | avalia uma partida contra suas regras |
| /config | ver/alterar: `live on/off`, `prematch on/off`, `ligas 71,39` ou `todas`, `mostrar posse,alvo,...` |
| /regras, /campos | listar regras e campos válidos |
| /regra_add JSON, /regra_del nome | regras pessoais (até 10) |
| /regra_global_add, /regra_global_del | regras globais (somente admin) |
| /historico | últimas 5 notificações |
| /pausar, /retomar | pausar/reativar |

Regra (todas as condições precisam ser verdadeiras):
```json
{"name":"pressao","mode":"live","conditions":[
 {"field":"minute","op":">=","value":20},
 {"field":"home_possession","op":">=","value":60},
 {"field":"home_shots_on_target","op":">=","value":5}]}
```
Regras ficam no banco; o `rules.json` só é lido quando o banco não tem regras.

### Exemplo de mensagem
```
⚽ ANÁLISE DE PARTIDA

Partida: Time Alfa x Time Beta
Competição: Liga Fictícia
Status: Ao vivo
Minuto: 40'
Placar: 1 x 0

Estatísticas observadas (fornecidas pela API):
- Posse de bola: Time Alfa 65% x 35% Time Beta
...
Critérios:
✅ pressao_ao_vivo
   atendido: home_possession >= 60 (observado: 65)

Fonte: API-Football (api-sports.io)
Última atualização: 28/10/2026 15:04:10
```
(Valores ilustrativos; o bot só exibe o que a API retornar. Dado ausente aparece como "indisponível" e a regra não dispara.)

## 5. 📊 Demonstração Visual e Resultados

### ⚡ Alertas Automáticos (Pré-Jogo vs. Ao Vivo)
Comparação entre os dois modos de monitoramento estatístico disparados pelo bot:

| Análise Pré-Jogo (Histórico) | Análise Ao Vivo (Tempo Real) |
| :---: | :---: |
| ![Análise Pré-Jogo](assets/analise_pre_jogo.jpeg) | ![Análise Ao Vivo](assets/analise_ao_vivo.jpeg) |

---

### 🤖 Interação, Customização e Monitoramento
Exemplos dos principais comandos de consulta, gestão de regras JSON e observabilidade da API:

| Listagem de Jogos (`/jogos`) | Consulta Sob Demanda (`/analisar`) |
| :---: | :---: |
| ![Comando Jogos](assets/comando_jogos.jpeg) | ![Comando Analisar](assets/comando_analisar.jpeg) |

| Regras Customizáveis (`/regras` e `/regra_add`) | Saúde da API e Histórico (`/status` e `/historico`) |
| :---: | :---: |
| ![Comando Regras](assets/comando_regras.jpeg) | ![Comando Status e Histórico](assets/comando_status_historico.jpeg) |

---

### 📢 Validação em Canal Real (Amostra Piloto)
Para validar o motor estatístico fora do ambiente de testes, o bot foi conectado a um canal de monitoramento no Telegram, onde foram emitidos **8 alertas** baseados nos critérios configurados:

| Alerta Emitido pelo Bot | Critério Confirmado (Green) | Critério Não Confirmado (Red) |
| :---: | :---: | :---: |
| ![Alerta Emitido](assets/canal_alerta_enviado.jpeg) | ![Resultado Green](assets/canal_resultado_green.jpeg) | ![Resultado Red](assets/canal_resultado_red.jpeg) |

#### Resumo da Amostra Observada
| Total de Alertas | Critérios Confirmados | Critérios Não Confirmados | Taxa de Assertividade |
| :---: | :---: | :---: | :---: |
| **8** | **5** | **3** | **62,5%** |

> **Transparência estatística:** A amostra registra integralmente todos os alertas disparados no período piloto, incluindo os 3 cenários em que o critério observado não se converteu no resultado esperado. O sistema reporta dados objetivos da API e não garante resultados futuros.

---

### 🧪 Qualidade de Código e Testes Automatizados
Execução da suíte de testes unitários e de integração (`pytest`), validando análise estatística, persistência, notificações e cliente HTTP sem dependência de rede:

| 29 testes aprovados com sucesso |
| :---: |
| ![Resultados Pytest](assets/pytest_resultados.jpeg) |


## 6. Consumo da API (importante)

Cada ciclo ao vivo gasta **1 requisição** (lista) **+ 1 por jogo analisado** (estatísticas). Com `LIVE_INTERVAL_SECONDS=300` e 10 jogos, são ~11 por ciclo, ~130/hora. Em plano de 100 requisições/dia isso acaba em minutos: ajuste `LIVE_INTERVAL_SECONDS`, `MAX_LIVE_MATCHES_PER_CYCLE` e filtre ligas (`/config ligas`). Ao atingir `API_DAILY_LIMIT` o bot para de consultar e registra o motivo em `/status`. O contador é local (zera se reiniciar); confirme o uso real no painel do provedor.

## 7. Servidor (funcionamento contínuo)

Exemplo systemd em Linux (`/etc/systemd/system/futbot.service`, ajuste caminhos e usuário):
```
[Unit]
Description=Bot de futebol
After=network-online.target

[Service]
WorkingDirectory=/opt/football_telegram_bot
ExecStart=/opt/football_telegram_bot/.venv/bin/python bot.py
Restart=always
User=futbot

[Install]
WantedBy=multi-user.target
```
`sudo systemctl enable --now futbot` · logs: `journalctl -u futbot -f` ou `logs/bot.log`. Rode apenas **uma instância** por token.

## 8. Problemas comuns

- *"Configuração incompleta"*: faltam variáveis no `.env`.
- *Bot não responde*: token errado, ou duas instâncias rodando (erro 409 Conflict nos logs).
- *"Acesso restrito"*: seu ID não está em `ALLOWED_CHAT_IDS`/`ADMIN_IDS`.
- *Sem alertas*: confira `/status`, `/regras`, `/config` (pausado? ligas?), e se a API tem estatísticas para a liga.
- *"limite da API atingido"*: aumente intervalos ou mude de plano.

## 9. Segurança

Tokens só no `.env` (ignorado pelo git). Os logs não gravam chaves, e o log do `httpx` (que expõe a URL com o token) é silenciado. **Token vazado:** no BotFather use `/revoke` e atualize o `.env`; **chave da API:** gere outra no painel do provedor, revogue a antiga e reinicie. Comandos de regra global exigem ID em `ADMIN_IDS`.

## 10. Limitações e o que depende de configuração externa

Implementado: todos os comandos, modos pré-jogo/ao vivo, regras configuráveis, preferências por usuário persistentes, antiduplicidade, limite diário, retentativas, testes.

Depende de você: criar o bot e a chave, plano da API adequado, servidor para rodar 24h.

Limitações: a cobertura de estatísticas varia por liga e plano (pode não haver dados ao vivo); a API tem atraso; os campos de forma recente usam o endpoint `fixtures?team&last`, cuja disponibilidade depende do plano (se falhar, a regra pré-jogo não dispara); o pré-jogo usa só histórico (não há estatísticas antes do jogo) e é uma média simples, não uma previsão; a regra considera apenas o mandante/visitante por campos separados; não há odds nem recomendação de aposta.
