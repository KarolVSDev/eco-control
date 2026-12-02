# Substituição temporária da base de ECOs

Use a substituição quando a renumeração de ITEM impedir a importação convencional e a planilha CTRL GERAL revisada representar toda a base desejada. Cada linha nova recebe um UUID. O histórico anterior mantém os UUIDs originais e continua disponível na consulta geral de histórico.

ECOs e campos manuais ou preenchidos pelo RPA que estiverem ausentes na planilha serão perdidos. Confira a planilha com os responsáveis por essas fontes antes da janela de manutenção.

## Habilitar e preparar

1. Reserve uma janela de manutenção com acesso de administrador ativo. Pause o agendamento e os reenvios do ECO Automation, suspenda importações Excel e bloqueie operacionalmente cadastros, edições e exclusões manuais. Aguarde as operações já iniciadas terminarem.
2. Confirme host, porta, banco e usuário. Em desenvolvimento, use a porta **5434** para validação manual com dados sintéticos e reserve **5435** para a integração automatizada. Mantenha o banco principal da porta **5433** fora desses procedimentos e preserve o `.env` principal. Use os arquivos Compose dos ambientes separadamente.
3. Configure `ENABLE_ECO_BASE_REPLACEMENT=true` no ambiente do backend de verificação e reinicie ou recrie somente o backend correspondente. Em Docker Compose, forneça a variável no ambiente do processo Compose ao recriar o backend. A interface consulta a disponibilidade após carregar as permissões. Para desabilitar, remova a variável ou defina `false` e reinicie ou recrie o backend.
4. Gere um dump PostgreSQL completo em formato customizado usando o serviço de conexão do ambiente selecionado. Registre a identidade, as contagens e o SHA-256 do arquivo. Valide com `pg_restore --list` e teste a restauração em um banco novo e isolado. Os comandos e a configuração protegida de credenciais estão no [runbook de limpeza](runbook-limpeza-base-ecos.md#1-preparar-e-verificar-um-backup).

## Executar e verificar

1. Na tela **ECO Control**, abra **Substituir base**, selecione o XLSX com a aba **CTRL GERAL** e clique em **Validar planilha**.
2. Compare o total atual com o backup e o total previsto com a planilha. Revise erros, duplicidades e avisos. Corrija todos os erros e duplicidades e gere outra prévia. Os avisos permitem confirmação.
3. Marque a declaração de backup, digite exatamente `SUBSTITUIR` e confirme dentro de 15 minutos da prévia. A declaração é administrativa e, por si só, não comprova existência ou validade do arquivo de backup.
4. Confira o total inserido, a ordem e os ITEMs (inclusive fórmulas), uma amostra dos campos e o evento `base_replacement` no histórico. O evento identifica quem confirmou, quando, o total anterior e o total inserido.
5. Em caso de conflito, verifique atividades concorrentes e gere nova prévia se a base ou os mapeamentos mudaram. Em caso de falha de rede, confira a base e o histórico antes de enviar outra confirmação.
6. Desabilite a opção após a verificação e retome as fontes de escrita. O PostgreSQL serializa a troca da tabela, mas operações que aguardam o bloqueio podem prosseguir após o commit. Mantenha a pausa operacional até concluir esta etapa.

## Recuperar a base

1. Mantenha pausadas as fontes de escrita e desabilite a substituição. Guarde um dump do estado atual antes da recuperação para preservar também os dados gerados após a substituição.
2. Restaure o dump anterior em um banco isolado, confira as contagens e teste a leitura dos ECOs e dos UUIDs originais. Use o [procedimento de restauração isolada](runbook-limpeza-base-ecos.md#2-testar-recuperação-em-banco-isolado).
3. Para restaurar somente os ECOs, exporte `public.ecos` do banco restaurado com os UUIDs, posições e timestamps originais. Valide a compatibilidade do esquema e carregue os dados em uma tabela temporária no alvo, na mesma sessão da recuperação. Compare a contagem com o dump e verifique que o alvo permanece na janela de manutenção e sem referências externas para `ecos`.
4. Com a equipe de banco de dados, execute em uma só transação o `LOCK TABLE public.ecos IN ACCESS EXCLUSIVE MODE`, a exclusão das linhas atuais e a inserção dos dados validados da tabela temporária. Use uma lista explícita de colunas e confira a quantidade antes do commit. Faça rollback em caso de divergência. Esse procedimento recupera os UUIDs originais e conserva o histórico atual, inclusive o evento de substituição.
5. Registre responsável, horário, backup usado e quantidades recuperadas no registro operacional. Confira a tabela e o histórico antes de liberar as fontes de escrita. Uma restauração integral requer avaliação separada porque pode descartar alterações de usuários, configurações ou histórico posteriores ao backup.
