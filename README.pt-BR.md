# InstaCLI

[English](README.md) · [Versões para download](../../releases)

Consulte a caixa de entrada do Instagram pelo terminal, indexe conversas recentes e pesquise o índice mesmo sem conexão. A distribuição Linux x86-64 inclui o Python em **um executável**. O Chrome, a sessão autenticada e o banco ficam fora dele. O serviço não responde mensagens. Este é um cliente não oficial do Instagram Web, sem vínculo com a Meta.

## Instalação e primeiro acesso

Baixe `instacli-linux-x86_64` e `SHA256SUMS` da mesma versão. Na pasta dos downloads:

```sh
sha256sum -c SHA256SUMS
sudo install -Dm755 instacli-linux-x86_64 /usr/local/libexec/instacli
sudo ln -s /usr/local/libexec/instacli /usr/local/bin/instacli
instacli --version
```

Se o link já existir, confira para onde aponta antes de alterar uma instalação anterior. Inicie o Chrome com seu usuário normal, em um perfil separado, e faça login manualmente no Instagram:

```sh
google-chrome --user-data-dir="$HOME/.config/instacli-chrome" \
  --remote-debugging-address=127.0.0.1 --remote-debugging-port=9222
instacli doctor
instacli session status
```

O `doctor` testa a conexão com o Chrome e procura as ferramentas de mídia. O `session status` verifica o acesso à caixa de entrada. **Não exponha a porta 9222**: quem acessa o depurador pode controlar o navegador autenticado. Use uma máquina confiável e não compartilhe perfil, cache ou banco.

## Da caixa de entrada à pesquisa offline

```sh
instacli inbox --limit 5 --json
instacli read THREAD_ID --limit 10 --json
instacli sync THREAD_ID --limit 20
instacli --read-only messages search 'reunião' --thread THREAD_ID
```

Troque `THREAD_ID` pelo ID exato mostrado por `inbox`. `read` não solicita recibo de leitura por padrão; `--mark-seen` solicita. `sync-recent` consulta até cinco conversas recentes e indexa até vinte mensagens por conversa. Rodar de novo atualiza os mesmos IDs: a contagem indica **registros processados**, não necessariamente mensagens novas. Não é backup integral, espelho de exclusões nem sincronização em tempo real.

## Status da atividade

```sh
instacli activity-status status   # consultar visibilidade atual
instacli activity-status on       # mostrar atividade
instacli activity-status off      # ocultar atividade
```

`on`/`off` alteram a configuração de privacidade da conta autenticada no Chrome. Ao desativar, você também deixa de ver a atividade de outras contas. O comando abre uma aba temporária em segundo plano, exige Instagram Web em português brasileiro ou inglês e recarrega a página para confirmar a alteração. A interface pode mudar; se a confirmação falhar, confira a configuração antes de tentar novamente. A consulta `status` também funciona com `--read-only`.

## Agendamento com systemd

Com o código-fonte em mãos e o executável instalado em `/usr/local/libexec`:

```sh
sudo install -m644 systemd/instacli-sync.{service,timer} /etc/systemd/system/
sudo systemctl daemon-reload
sudo systemctl start instacli-sync.service
sudo journalctl -u instacli-sync.service -n 10
sudo systemctl enable --now instacli-sync.timer
systemctl list-timers instacli-sync.timer
```

O timer dispara após o boot e dez minutos após o término de cada ciclo. É normal o **serviço** terminar e voltar a `inactive (dead)` com código zero; o **timer** fica ativo. A conta dinâmica do serviço grava um índice privado, separado do índice do terminal. Para consultar esse banco sem abrir suas permissões:

```sh
sudo env INSTACLI_STORE_DIR=/var/lib/instacli/store /usr/local/libexec/instacli --read-only messages search 'reunião'
```

## Comandos, privacidade e diagnóstico

- `--read-only` ou `INSTACLI_READONLY=1` permite `doctor` e `messages search`. O sync escreve no banco e por isso é bloqueado nesse modo.
- `send THREAD_ID --text '…'` envia uma DM de verdade. Abrir a conversa para enviar pode marcá-la como vista. `send-mim` aceita mensagens divididas. Se o resultado for incerto, confira a conversa antes de repetir. O `reply` com citação está desabilitado: o backend não confirma o alvo com segurança.
- `INSTACLI_RUNTIME_DIR` usa `~/.local/state/instacli` por padrão. `INSTACLI_STORE_DIR` permite separar o banco desse diretório. Use perfis de navegador e diretórios distintos para contas diferentes. Nunca publique esses arquivos.
- `media` é experimental. O processamento de vídeo precisa de `ffmpeg` e `ffprobe`. Para análise visual opcional, `INSTACLI_VISION_CMD` recebe o caminho de um executável confiável, chamado com `--prompt TEXTO CAMINHO_DA_IMAGEM`. Verifique para onde ele envia os dados antes de usar com mídia privada.
- Chrome não aparece? Confira o endereço local de depuração. Sessão expirada? Entre pelo navegador. Se o Instagram limitar as consultas ou mudar o formato das respostas, pare o timer e examine o log, em vez de aumentar a frequência.

## Compilar ou remover

No Linux, com Python 3.10 ou superior, a partir de uma cópia limpa do código:

```sh
python3 -m venv .venv
.venv/bin/pip install -r requirements-build.txt
.venv/bin/pyinstaller --clean --noconfirm instacli.spec
./dist/instacli --version
```

Para interromper a rotina, use `sudo systemctl disable --now instacli-sync.timer` e `sudo systemctl stop instacli-sync.service`. Para desinstalar as unidades, remova os dois arquivos instalados em `/etc/systemd/system` e execute `sudo systemctl daemon-reload`. O histórico em `/var/lib/instacli` e o perfil do Chrome ficam preservados; ambos contêm dados privados.
