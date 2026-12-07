# Teraps

Assistente pessoal para Linux com janela de desktop instalada no KDE do Bazzite. Abra **Teraps** no menu de aplicativos.

## Uso

- **Conversa** aceita teclado e ditado em português. Clique em **Microfone**, fale e clique novamente para encerrar a gravação. Revise a transcrição antes de enviar. Use **Ouvir resposta** ou ative **Voz automática**.
- **Pesquisa** usa a internet quando você começa com “Pesquise sobre”, ativa **Buscar na web** ou pede algumas categorias de informações atuais, como previsão do tempo. Cada resposta de pesquisa inclui links e trechos devolvidos pelo buscador.
- **Anotações e lembretes** aceitam pedidos como “Anote comprar pão” e “Me lembre em 15 minutos de conferir o forno”. O Teraps entrega lembretes no KDE enquanto a sessão está ativa e tenta entregar os vencidos na próxima sessão.
- **Memória** aceita “Lembre que prefiro respostas curtas”. O assistente recupera preferências relacionadas ao pedido e usa as mais recentes como contexto. Consulte em **Memória** ou pergunte “Minhas preferências”. Excluir um item o retira da memória usada em respostas futuras. A conversa em que você o registrou continua no histórico.
- **Sistema** aceita “Status do sistema” e “Abra arquivos”, “Abra Chrome”, “Abra configurações” e os demais comandos de “Ajuda”.

## Componentes

A janela GTK carrega a interface empacotada pelo WebKit. As solicitações ao serviço de fundo usam um socket Unix privado da sessão. Links de pesquisa abrem no navegador padrão. O Qwen2.5 1.5B roda no processo por meio do llama.cpp. O Whisper base reconhece o áudio localmente e o Piper sintetiza as respostas, com eSpeak NG como alternativa. A busca envia os termos da consulta aos buscadores configurados via DDGS e ao feed de resultados do Bing quando necessário. O SQLite usa WAL, transações, versão de esquema e um índice de lembretes pendentes. Conversas e itens ficam em `.runtime/teraps.sqlite3`. Para copiar o banco em uso, faça um backup com a API de backup do SQLite.

A integração com o KDE inclui um serviço da sessão gráfica, um atalho, abertura de aplicativos conhecidos e notificações. Ações locais são interpretadas por comandos definidos no código. O modelo pode cometer erros na conversa ou na síntese de fontes. O acesso ao microfone é ativado pelo botão de gravação ou pelo atalho de ditado.

## Reinstalação e diagnóstico

Execute `./install.sh` para preparar o ambiente Python, verificar os modelos, instalar o atalho e reiniciar o serviço. O instalador requer Python 3 com venv e PyGObject, GTK 4, WebKitGTK 6, curl, sha256sum, ffmpeg, eSpeak NG, notify-send, xdg-open e systemd de usuário. Uma instalação que precise compilar o llama.cpp também requer um compilador C/C++. Os modelos de conversa, reconhecimento e síntese ocupam cerca de 1,2 GB.

- Estado do serviço com `systemctl --user status teraps.service`
- Logs com `journalctl --user -u teraps.service -n 50 --no-pager`
- Reinício com `systemctl --user restart teraps.service`

## Referências da pesquisa

- Assistente extensível para Linux com habilidades e voz. [OpenVoiceOS](https://github.com/OpenVoiceOS/OpenVoiceOS)
- Pipeline de voz com opção de processamento local e integração residencial. [Home Assistant Assist](https://www.home-assistant.io/voice_control/)
- Reconhecimento de fala no próprio computador. [whisper.cpp](https://github.com/ggml-org/whisper.cpp)
- Busca de texto em múltiplos provedores. [DDGS](https://github.com/deedy5/ddgs)

## Espaço de trabalho

Abra **Espaço de trabalho** na barra lateral. Em **Configurações**, informe os caminhos das subpastas pessoais que o Teraps pode consultar, por exemplo `~/Documentos` e `~/Downloads`, um por linha. Escolha arquivos e pastas dentro desses caminhos nos painéis. O Teraps usa o Baloo quando a busca indexada está disponível e também procura por nome.

- **Retomar** guarda vários pontos do mesmo projeto, com próximo passo, decisões, pendências, link e arquivo opcionais. **Retomar** abre os materiais e mostra o próximo passo. A conversa aceita “Guarde onde parei em orçamento: conferir os totais” e “Retome orçamento”. Por voz, o Teraps usa o ponto mais recente desse projeto. Use o painel para retomar qualquer ponto anterior.
- **Lembretes** aceita data, hora, recorrência diária ou semanal e conclusão. Na conversa, experimente “Me lembre amanhã às 8h de conferir a agenda” ou “Me lembre toda segunda às 9h de revisar os gastos”.
- **Contexto** oferece abertura de uma pasta habilitada e fim de uma sessão de foco. **Avisos** mostra o motivo do aviso e permite adiá-lo ou pausar a regra. A detecção de pasta usa eventos locais do Linux. Uma abertura feita por outro processo, como um indexador, também pode gerar o evento.
- **Rotinas** encadeia ações explícitas por voz, botão, horário diário ou evento local. Informe uma por linha, como `app arquivos`, `abrir ~/Documentos/plano.pdf`, `site https://bazzite.gg/`, `anotar revisar materiais` e `foco 25`. Na conversa, use “Execute rotina estudos”. O foco pode adiar avisos das regras configuradas para respeitá-lo.
- **Capturas** guarda trechos, links e arquivos selecionados. O botão **Guardar fonte** salva um trecho da busca no painel. Capturas e conversas aparecem na busca do **Histórico**.
- **Monitorar** verifica páginas públicas em intervalos de pelo menos 15 minutos durante a sessão gráfica. Pode avisar quando o texto muda ou quando o preço cai. Para preço, a página precisa publicar moeda e valor em metadados legíveis, como dados estruturados de produto. A primeira leitura serve de referência.
- **Decisões** guarda critérios, escolha e até cinco fontes. Use **Salvar referência** para registrar uma leitura e **Comparar agora** para rever o texto e o preço. Mudanças são indicadas com evidências de antes e depois, quando disponíveis.
- **Organizar** simula a movimentação por extensão entre duas pastas habilitadas no mesmo sistema de arquivos. Após a simulação, use **Executar plano** ou mantenha o plano para revisar. **Desfazer movimentações** reverte os arquivos que ainda correspondem ao registro. O plano mostra conflitos sem substituir arquivos existentes.
- **Memória** permite editar origem, escopo e validade. Use um escopo como `orçamento` para aplicar a preferência a conversas sobre esse assunto. Preferências expiradas saem do contexto da IA. A origem pode ser o pedido feito na conversa ou uma descrição inserida no painel.
- **Configurações** exporta e restaura um backup dos registros e conversas. O JSON contém dados pessoais em texto legível. Guarde-o no local de sua escolha. A restauração substitui os registros locais após confirmação.

Na conversa, ative **Ler páginas** para consultar o texto das fontes públicas. A lista distingue páginas efetivamente consultadas dos trechos retornados pelo buscador. Páginas que exigem login, JavaScript ou bloqueiam a leitura automática podem devolver apenas o trecho do buscador.

## Voz no KDE

Pressione **Meta + Shift + Y** para começar e encerrar um ditado pelo microfone padrão do KDE. A gravação tem limite de 45 segundos. Quando há fala reconhecida, a janela do Teraps recebe a transcrição para revisão. Veja a entrada padrão em **Espaço de trabalho → Configurações**. O botão de microfone da conversa usa a mesma entrada padrão do atalho.

A voz principal é Piper com o modelo Faber em português brasileiro. A instalação prepara um Python separado para o Piper. Se esse componente estiver indisponível, o Teraps usa eSpeak NG. Use **Parar voz** para interromper uma resposta em reprodução.

- **Agenda** guarda compromissos locais com início, fim, local e notas. Pergunte “Minha agenda” para listar os compromissos de hoje.
- **Casa inteligente** conecta um servidor Home Assistant que você configurar e controla as luzes, tomadas, ventiladores e botões virtuais selecionados. O token fica em um arquivo local de acesso restrito e fica fora do backup de registros. Use um servidor de confiança. Ao manter o mesmo endereço, deixe o campo do token em branco para reutilizá-lo.
