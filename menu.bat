@echo off
chcp 65001 >nul
cd /d "%~dp0"

:menu
cls
echo ============================================
echo  Freshdesk ETL
echo ============================================
echo.
echo   1. Cargar hasta ahora y terminar
echo   2. Cargar y seguir escuchando (cada minuto)
echo   3. Cargar entre fechas
echo   4. Chequear resueltos
echo   5. Sincronizar grupos, tecnicos, contactos y empresas
echo   6. Vectorizar tickets
echo   7. Metricas de un ticket / ultimos
echo   8. Leer cluster en bulk
echo   9. Clasificar ticket (Ollama local)
echo  10. Adjuntos de tickets (Blob + texto)
echo   0. Salir
echo.
set "opcion="
set /p opcion=Seleccione una opcion:

if "%opcion%"=="1" goto cargar_una
if "%opcion%"=="2" goto cargar_loop
if "%opcion%"=="3" goto cargar_fechas
if "%opcion%"=="4" goto resueltos
if "%opcion%"=="5" goto sincronizar_entidades
if "%opcion%"=="6" goto embeddings
if "%opcion%"=="7" goto metricas
if "%opcion%"=="8" goto leer_cluster
if "%opcion%"=="9" goto clasificar_local
if "%opcion%"=="10" goto adjuntos
if "%opcion%"=="0" exit /b
goto menu

:cargar_una
echo.
echo  Cargando tickets y conversaciones desde el ultimo updated_at...
echo.
py -u -m cli.cargar
echo.
pause
goto menu

:cargar_loop
echo.
echo  Modo escucha: carga cada 60 segundos y acumula resultados.
echo  A las 03:00 sincroniza grupos, tecnicos, contactos y empresas.
echo  A las 00:00, 06:00 y 18:00 chequea resueltos/cerrados (status 4/5).
echo  Presione Ctrl+C para detener.
echo.
py -u -m cli.cargar --loop --intervalo 60 --entidades-horarios 3
echo.
pause
goto menu

:cargar_fechas
echo.
set "desde="
set "hasta="
set /p desde=DESDE (AAAAMMDD, ej 20260701):
set /p hasta=HASTA (AAAAMMDD, ej 20260731):
echo.
py -u -m cli.cargar --desde %desde% --hasta %hasta%
echo.
pause
goto menu

:resueltos
echo.
py -u -m cli.check_resueltos
echo.
pause
goto menu

:embeddings
echo.
echo  Vectorizando tickets con Foundry (text-embedding-3-small, 768)...
echo  Escribe en observacion.Vectorizacion. No usa Ollama.
echo.
py -u -m cli.vectorizar --modo backfill --limite 500
echo.
:embeddings_fin
echo ============================================
echo  Vectorizacion de tickets finalizada
echo ============================================
pause
goto menu

:sincronizar_entidades
cls
echo ============================================
echo  FRESHDESK: GRUPOS, TECNICOS, CONTACTOS Y EMPRESAS
echo ============================================
echo.
echo  Sincroniza catalogos de Freshdesk -> tablas
echo  freshdesk.Grupo / Tecnico / Contacto / Empresa
echo  via MERGE por PK, incremental por MAX(updated_at).
echo.
echo   1. Sincronizar TODO (grupos + tecnicos + contactos + empresas)
echo   2. Solo grupos
echo   3. Solo tecnicos (empleados/agentes)
echo   4. Solo contactos + empresas (clientes)
echo   5. Elegir entidades manualmente
echo   0. Volver al menu principal
echo.
set "opcion_ent="
set /p opcion_ent=Seleccione una opcion:

if "%opcion_ent%"=="1" goto sync_todo
if "%opcion_ent%"=="2" goto sync_grupos
if "%opcion_ent%"=="3" goto sync_tecnicos
if "%opcion_ent%"=="4" goto sync_clientes
if "%opcion_ent%"=="5" goto sync_manual
if "%opcion_ent%"=="0" goto menu
goto sincronizar_entidades

:sync_todo
echo.
echo  Sincronizando TODAS las entidades (grupos, tecnicos, contactos, empresas)...
echo.
py -u -m cli.sincronizar_entidades
echo.
echo ============================================
echo  Sincronizacion finalizada
echo ============================================
pause
goto menu

:sync_grupos
echo.
py -u -m cli.sincronizar_entidades grupos
echo.
pause
goto menu

:sync_tecnicos
echo.
py -u -m cli.sincronizar_entidades tecnicos
echo.
pause
goto menu

:sync_clientes
echo.
py -u -m cli.sincronizar_entidades contactos empresas
echo.
pause
goto menu

:sync_manual
echo.
echo  Escriba las entidades separadas por espacio
echo  (ej: grupos tecnicos  o  contactos empresas  o  grupos tecnicos contactos empresas)
echo.
set "ents="
set /p ents=Entidades:
if "%ents%"=="" goto sincronizar_entidades
py -u -m cli.sincronizar_entidades %ents%
echo.
pause
goto menu

:metricas
echo.
echo  1. Un ticket
echo  2. Ultimos N tickets
echo  0. Volver
set "sub="
set /p sub=Opcion:
if "%sub%"=="1" goto metricas_ticket
if "%sub%"=="2" goto metricas_ultimos
if "%sub%"=="0" goto menu
goto metricas

:metricas_ticket
set "tid="
set /p tid=Ticket ID:
if "%tid%"=="" goto metricas
py -u -m cli.metricas --ticket %tid%
pause
goto metricas

:metricas_ultimos
set "n="
set /p n=Cantidad (default 20):
if "%n%"=="" set "n=20"
py -u -m cli.metricas --ultimos %n%
pause
goto metricas

:leer_cluster
echo.
set "ids="
set /p ids=Ticket IDs separados por espacio:
if "%ids%"=="" goto menu
py -u -m cli.leer_cluster_bulk --tickets %ids%
pause
goto menu

:clasificar_local
echo.
set "tid="
set /p tid=Ticket ID:
if "%tid%"=="" goto menu
py -u -m cli.clasificar_ticket_local --ticket %tid%
pause
goto menu

:adjuntos
echo.
set "tid="
set /p tid=Ticket ID (vacio = pendientes): 
if "%tid%"=="" goto adjuntos_pendientes
py -u -m cli.adjuntos --ticket %tid%
echo.
set "ap="
set /p ap=Aplicar? (s/N): 
if /i "%ap%"=="s" py -u -m cli.adjuntos --ticket %tid% --aplicar
pause
goto menu

:adjuntos_pendientes
py -u -m cli.adjuntos --limite 25
echo.
set "ap="
set /p ap=Aplicar? (s/N): 
if /i "%ap%"=="s" py -u -m cli.adjuntos --limite 25 --aplicar
pause
goto menu
