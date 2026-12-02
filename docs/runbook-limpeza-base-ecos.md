# Runbook: limpeza e recuperação da base de ECOs

Siga este procedimento antes de executar `DELETE /api/v1/ecos/bulk/all` em produção. A operação remove todas as linhas de `ecos`. Usuários, permissões, configurações, tabelas auxiliares e o histórico existente permanecem. A própria limpeza gera um evento de auditoria em `eco_history`.

## 1. Preparar e verificar um backup

1. Agende uma janela de manutenção e pause temporariamente novos envios do Excel e execuções do RPA. O bloqueio exclusivo da tabela `ecos` aguarda transações em andamento que já acessaram ECOs e bloqueia leituras e escritas nessa tabela até o commit. Novas operações podem começar depois da limpeza; por isso, mantenha as fontes pausadas até validar a base vazia.
2. Obtenha as conexões por meio do cofre de segredos aprovado. Configure um arquivo `pg_service.conf` protegido por ACL, com serviços separados para produção e teste. Use um `pgpass.conf` protegido para as senhas; não coloque credenciais em argumentos, scripts, logs ou histórico do terminal. `PG_SERVICE_PROD` deve conter apenas o nome do serviço de produção:

```powershell
$env:PGSERVICEFILE = 'C:\Secure\postgresql\pg_service.conf'
$env:PGPASSFILE = 'C:\Secure\postgresql\pgpass.conf'
$env:PG_SERVICE_PROD = 'eco_prod_backup'
```

3. Registre a identidade do alvo e as contagens antes do backup. Proteja esse arquivo como o próprio dump:

```powershell
$backupPath = ".\eco-control-$(Get-Date -Format 'yyyyMMdd-HHmmss').dump"
$countsPath = "$backupPath.counts.txt"
psql --dbname="service=$env:PG_SERVICE_PROD" --no-psqlrc --tuples-only --no-align --set ON_ERROR_STOP=1 --command="SELECT current_database(), inet_server_addr(), inet_server_port(); SELECT 'ecos', count(*) FROM ecos UNION ALL SELECT 'eco_history', count(*) FROM eco_history UNION ALL SELECT 'users', count(*) FROM users UNION ALL SELECT 'analyst_permissions', count(*) FROM analyst_permissions UNION ALL SELECT 'field_permissions', count(*) FROM field_permissions UNION ALL SELECT 'obu_au_mappings', count(*) FROM obu_au_mappings UNION ALL SELECT 'owner_group_mappings', count(*) FROM owner_group_mappings UNION ALL SELECT 'managers', count(*) FROM managers;" | Set-Content -LiteralPath $countsPath -Encoding utf8
if ($LASTEXITCODE -ne 0) { throw 'Não foi possível registrar a identidade e as contagens.' }
```

4. Gere um dump customizado completo e valide que ele pode ser lido:

```powershell
pg_dump --format=custom --file="$backupPath" --dbname="service=$env:PG_SERVICE_PROD"
if ($LASTEXITCODE -ne 0) { throw 'pg_dump falhou.' }
if ((Get-Item -LiteralPath $backupPath).Length -eq 0) { throw 'Backup vazio.' }
pg_restore --list "$backupPath" | Out-File "$backupPath.list"
if ($LASTEXITCODE -ne 0) { throw 'Não foi possível ler o índice do backup.' }
Get-FileHash -LiteralPath $backupPath -Algorithm SHA256
```

5. Armazene o dump, a lista de objetos, o arquivo de contagens e o hash no repositório de backup aprovado, com controle de acesso e retenção compatíveis com os dados da empresa.

## 2. Testar recuperação em banco isolado

1. Configure `PG_SERVICE_RESTORE` como um serviço de uma instância de teste isolada, nunca o serviço de produção. O serviço deve conectar inicialmente ao banco administrativo `postgres`. Confirme visualmente host, porta e banco antes de criar o banco de recuperação:

```powershell
$env:PG_SERVICE_RESTORE = 'eco_test_restore_admin'
psql --dbname="service=$env:PG_SERVICE_RESTORE" --no-psqlrc --tuples-only --no-align --command="SELECT current_database(), inet_server_addr(), inet_server_port();"
```

2. Crie um banco novo com nome exclusivo e confirme que o serviço ainda aponta para a instância isolada:

```powershell
$restoreDatabase = "eco_control_restore_$(Get-Date -Format 'yyyyMMdd_HHmmss')"
createdb --maintenance-db="service=$env:PG_SERVICE_RESTORE" "$restoreDatabase"
if ($LASTEXITCODE -ne 0) { throw 'Não foi possível criar o banco isolado de recuperação.' }
$restoreConnection = "service=$env:PG_SERVICE_RESTORE dbname=$restoreDatabase"
psql --dbname="$restoreConnection" --no-psqlrc --tuples-only --no-align --command="SELECT current_database(), inet_server_addr(), inet_server_port();"
```

3. Restaure sem `--clean` ou `--create`, exclusivamente no banco novo da instância de teste:

```powershell
pg_restore --exit-on-error --no-owner --dbname="$restoreConnection" "$backupPath"
if ($LASTEXITCODE -ne 0) { throw 'A restauração isolada falhou.' }
```

4. Compare as contagens restauradas com o arquivo `*.counts.txt` e confirme que `eco_history.eco_id` não depende de chave estrangeira para `ecos`. A restauração de teste deve concluir antes de usar a operação em produção.
5. Não reutilize nem remova volumes Docker para este procedimento. Preserve o dump original até concluir a validação manual e o prazo de retenção.

## 3. Executar e verificar a limpeza

1. Confirme novamente host, porta e nome do banco de produção, o backup restaurado com sucesso e a pausa de novas importações.
2. Na página **Configurações → Gerenciamento de dados**, confira a quantidade exibida, clique **Limpar base de ECOs**, digite exatamente `EXCLUIR` e confirme.
3. Compare `deleted_rows` com a contagem `ecos` do arquivo pré-backup. Verifique que `ecos` está vazio, que `eco_history` contém um evento com `action=deleted` e `field_key=bulk_delete_all`, e que as linhas anteriores do histórico e as contagens das outras tabelas permanecem.
4. Reative as fontes de escrita somente após a validação manual.

## 4. Recuperar a partir do backup

Restaure primeiro em um banco isolado seguindo a seção 2 e valide as tabelas. Se for necessária recuperação na produção, obtenha aprovação operacional, pare os escritores, confirme por duas pessoas a identidade exata do alvo e execute o procedimento de restore aprovado pela equipe de banco de dados. Uma restauração completa substitui o estado do banco de destino desde o horário do backup e pode descartar alterações posteriores; nunca execute o restore de produção como parte do teste da funcionalidade.
