-- ============================================================================
-- 001_instalacion.sql  —  INSTALACIÓN DESDE CERO
--
-- Crea todo lo que usan la carga de Freshdesk y los timers de function_app.py:
--   1. freshdesk.*   : tickets, conversaciones, eventos y catálogos
--   2. freshdesk.*   : cursor de carga, reintentos, consumo y cuota de la API
--   3. observacion.* : adjuntos (referencia, texto y fragmentos)
--   4. observacion.* : vectores de contexto de los tickets
--
-- No copia datos ni borra nada. Idempotente: se puede volver a correr.
-- Requiere SQL Server 2025 o Azure SQL (tipo VECTOR).
-- ============================================================================

SET NOCOUNT ON;
SET XACT_ABORT ON;
GO

-- ============================================================================
-- 1. Esquema freshdesk
-- ============================================================================
IF SCHEMA_ID('freshdesk') IS NULL
    EXEC('CREATE SCHEMA freshdesk');
GO

IF OBJECT_ID('freshdesk.EstadoTicket', 'U') IS NULL
CREATE TABLE freshdesk.EstadoTicket (
    Id       TINYINT       NOT NULL CONSTRAINT PK_freshdesk_EstadoTicket PRIMARY KEY,
    Nombre   NVARCHAR(60)  NOT NULL,
    EsFinal  BIT           NOT NULL CONSTRAINT DF_freshdesk_EstadoTicket_EsFinal DEFAULT 0,
    Orden    TINYINT       NOT NULL
);
GO

IF OBJECT_ID('freshdesk.PrioridadTicket', 'U') IS NULL
CREATE TABLE freshdesk.PrioridadTicket (
    Id     TINYINT      NOT NULL CONSTRAINT PK_freshdesk_PrioridadTicket PRIMARY KEY,
    Nombre NVARCHAR(10) NOT NULL,
    Orden  TINYINT      NOT NULL
);
GO

IF OBJECT_ID('freshdesk.Empresa', 'U') IS NULL
CREATE TABLE freshdesk.Empresa (
    Id            BIGINT        NOT NULL CONSTRAINT PK_freshdesk_Empresa PRIMARY KEY,
    Nombre        NVARCHAR(500) NOT NULL,
    Descripcion   NVARCHAR(MAX) NULL,
    Cuit          CHAR(11)      NULL,
    Bandera       NVARCHAR(50)  NULL,
    CreadoEn      DATETIME2(3)  NULL,
    ActualizadoEn DATETIME2(3)  NULL
);
GO

IF OBJECT_ID('freshdesk.Grupo', 'U') IS NULL
CREATE TABLE freshdesk.Grupo (
    Id            BIGINT        NOT NULL CONSTRAINT PK_freshdesk_Grupo PRIMARY KEY,
    Nombre        NVARCHAR(500) NOT NULL,
    CreadoEn      DATETIME2(3)  NULL,
    ActualizadoEn DATETIME2(3)  NULL
);
GO

IF OBJECT_ID('freshdesk.Tecnico', 'U') IS NULL
CREATE TABLE freshdesk.Tecnico (
    Id            BIGINT        NOT NULL CONSTRAINT PK_freshdesk_Tecnico PRIMARY KEY,
    Nombre        NVARCHAR(500) NULL,
    Correo        NVARCHAR(500) NULL,
    ContactoId    BIGINT        NULL,
    Puesto        NVARCHAR(255) NULL,
    EsActivo      BIT           NOT NULL CONSTRAINT DF_freshdesk_Tecnico_Activo DEFAULT 0,
    CreadoEn      DATETIME2(3)  NULL,
    ActualizadoEn DATETIME2(3)  NULL
);
GO

IF OBJECT_ID('freshdesk.Contacto', 'U') IS NULL
CREATE TABLE freshdesk.Contacto (
    Id            BIGINT        NOT NULL CONSTRAINT PK_freshdesk_Contacto PRIMARY KEY,
    Nombre        NVARCHAR(500) NULL,
    Correo        NVARCHAR(500) NULL,
    Telefono      NVARCHAR(100) NULL,
    Celular       NVARCHAR(100) NULL,
    EmpresaId     BIGINT        NULL CONSTRAINT FK_freshdesk_Contacto_Empresa REFERENCES freshdesk.Empresa(Id),
    Puesto        NVARCHAR(500) NULL,
    EsActivo      BIT           NOT NULL CONSTRAINT DF_freshdesk_Contacto_Activo DEFAULT 0,
    CreadoEn      DATETIME2(3)  NULL,
    ActualizadoEn DATETIME2(3)  NULL
);
GO

IF OBJECT_ID('freshdesk.Ticket', 'U') IS NULL
CREATE TABLE freshdesk.Ticket (
    Id                 BIGINT         NOT NULL CONSTRAINT PK_freshdesk_Ticket PRIMARY KEY,
    Asunto             NVARCHAR(1000) NOT NULL,
    Descripcion        NVARCHAR(MAX)  NULL,
    EstadoId           TINYINT        NOT NULL CONSTRAINT FK_freshdesk_Ticket_Estado REFERENCES freshdesk.EstadoTicket(Id),
    PrioridadId        TINYINT        NULL CONSTRAINT FK_freshdesk_Ticket_Prioridad REFERENCES freshdesk.PrioridadTicket(Id),
    Tipo               NVARCHAR(255)  NULL,
    CorreoSolicitante  NVARCHAR(500)  NULL,
    FechaCreacion      DATETIME2(3)   NOT NULL,
    FechaActualizacion DATETIME2(3)   NOT NULL,
    ContactoId         BIGINT         NULL CONSTRAINT FK_freshdesk_Ticket_Contacto REFERENCES freshdesk.Contacto(Id),
    TecnicoId          BIGINT         NULL CONSTRAINT FK_freshdesk_Ticket_Tecnico REFERENCES freshdesk.Tecnico(Id),
    GrupoId            BIGINT         NULL CONSTRAINT FK_freshdesk_Ticket_Grupo REFERENCES freshdesk.Grupo(Id),
    EmpresaId          BIGINT         NULL CONSTRAINT FK_freshdesk_Ticket_Empresa REFERENCES freshdesk.Empresa(Id),
    FechaImportacion   DATETIME2(3)   NOT NULL CONSTRAINT DF_freshdesk_Ticket_Import DEFAULT SYSUTCDATETIME()
);
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_freshdesk_Ticket_FechaActualizacion' AND object_id = OBJECT_ID('freshdesk.Ticket'))
    CREATE INDEX IX_freshdesk_Ticket_FechaActualizacion ON freshdesk.Ticket(FechaActualizacion);
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_freshdesk_Ticket_Contacto' AND object_id = OBJECT_ID('freshdesk.Ticket'))
    CREATE INDEX IX_freshdesk_Ticket_Contacto ON freshdesk.Ticket(ContactoId);
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_freshdesk_Ticket_Tecnico' AND object_id = OBJECT_ID('freshdesk.Ticket'))
    CREATE INDEX IX_freshdesk_Ticket_Tecnico ON freshdesk.Ticket(TecnicoId);
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_freshdesk_Ticket_Grupo' AND object_id = OBJECT_ID('freshdesk.Ticket'))
    CREATE INDEX IX_freshdesk_Ticket_Grupo ON freshdesk.Ticket(GrupoId);
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_freshdesk_Ticket_Empresa' AND object_id = OBJECT_ID('freshdesk.Ticket'))
    CREATE INDEX IX_freshdesk_Ticket_Empresa ON freshdesk.Ticket(EmpresaId);
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_freshdesk_Ticket_Estado' AND object_id = OBJECT_ID('freshdesk.Ticket'))
    CREATE INDEX IX_freshdesk_Ticket_Estado ON freshdesk.Ticket(EstadoId);
GO

IF OBJECT_ID('freshdesk.Conversacion', 'U') IS NULL
CREATE TABLE freshdesk.Conversacion (
    Id               BIGINT        NOT NULL CONSTRAINT PK_freshdesk_Conversacion PRIMARY KEY,
    TicketId         BIGINT        NOT NULL CONSTRAINT FK_freshdesk_Conversacion_Ticket REFERENCES freshdesk.Ticket(Id),
    AutorId          BIGINT        NULL,
    AutorTipo        NVARCHAR(20)  NULL CONSTRAINT CK_freshdesk_Conversacion_Autor
                                   CHECK (AutorTipo IN ('Cliente','Tecnico','Sistema')),
    Cuerpo           NVARCHAR(MAX) NULL,
    EsEntrante       BIT           NOT NULL CONSTRAINT DF_freshdesk_Conversacion_Entrante DEFAULT 0,
    EsPrivada        BIT           NOT NULL CONSTRAINT DF_freshdesk_Conversacion_Privada DEFAULT 0,
    CreadoEn         DATETIME2(3)  NULL,
    ActualizadoEn    DATETIME2(3)  NULL,
    FechaImportacion DATETIME2(3)  NOT NULL CONSTRAINT DF_freshdesk_Conversacion_Import DEFAULT SYSUTCDATETIME()
);
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_freshdesk_Conversacion_Ticket' AND object_id = OBJECT_ID('freshdesk.Conversacion'))
    CREATE INDEX IX_freshdesk_Conversacion_Ticket ON freshdesk.Conversacion(TicketId, CreadoEn) INCLUDE (EsEntrante);
GO

-- Apoyo a reporte.TicketTiempo: las ramas sobre Conversacion filtran EsPrivada = 0
-- y agrupan/ordenan por TicketId, CreadoEn. Evita el scan del clustered (2,3 GB).
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = N'IX_freshdesk_Conversacion_EsPrivada' AND object_id = OBJECT_ID(N'freshdesk.Conversacion'))
    CREATE INDEX IX_freshdesk_Conversacion_EsPrivada
        ON freshdesk.Conversacion (EsPrivada, TicketId, CreadoEn) INCLUDE (EsEntrante);
GO

IF OBJECT_ID('freshdesk.TicketEvento', 'U') IS NULL
CREATE TABLE freshdesk.TicketEvento (
    Id           BIGINT       IDENTITY(1,1) NOT NULL CONSTRAINT PK_freshdesk_TicketEvento PRIMARY KEY,
    TicketId     BIGINT       NOT NULL CONSTRAINT FK_freshdesk_TicketEvento_Ticket REFERENCES freshdesk.Ticket(Id),
    EstadoId     TINYINT      NULL CONSTRAINT FK_freshdesk_TicketEvento_Estado REFERENCES freshdesk.EstadoTicket(Id),
    PrioridadId  TINYINT      NULL CONSTRAINT FK_freshdesk_TicketEvento_Prioridad REFERENCES freshdesk.PrioridadTicket(Id),
    TecnicoId    BIGINT       NULL CONSTRAINT FK_freshdesk_TicketEvento_Tecnico REFERENCES freshdesk.Tecnico(Id),
    GrupoId      BIGINT       NULL CONSTRAINT FK_freshdesk_TicketEvento_Grupo REFERENCES freshdesk.Grupo(Id),
    OcurridoEn   DATETIME2(3) NULL,
    RegistradoEn DATETIME2(3) NOT NULL CONSTRAINT DF_freshdesk_TicketEvento_Reg DEFAULT SYSUTCDATETIME(),
    Huella       CHAR(64)     NOT NULL
);
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'UX_freshdesk_TicketEvento_Huella' AND object_id = OBJECT_ID('freshdesk.TicketEvento'))
    CREATE UNIQUE INDEX UX_freshdesk_TicketEvento_Huella ON freshdesk.TicketEvento(Huella);
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_freshdesk_TicketEvento_Ticket' AND object_id = OBJECT_ID('freshdesk.TicketEvento'))
    CREATE INDEX IX_freshdesk_TicketEvento_Ticket ON freshdesk.TicketEvento(TicketId, OcurridoEn);
GO

IF OBJECT_ID('freshdesk.EmpresaDominio', 'U') IS NULL
CREATE TABLE freshdesk.EmpresaDominio (
    EmpresaId BIGINT       NOT NULL CONSTRAINT FK_freshdesk_EmpresaDominio_Empresa REFERENCES freshdesk.Empresa(Id),
    Dominio   NVARCHAR(255) NOT NULL,
    CONSTRAINT PK_freshdesk_EmpresaDominio PRIMARY KEY (EmpresaId, Dominio)
);
GO

IF OBJECT_ID('freshdesk.ContactoCorreo', 'U') IS NULL
CREATE TABLE freshdesk.ContactoCorreo (
    ContactoId BIGINT       NOT NULL CONSTRAINT FK_freshdesk_ContactoCorreo_Contacto REFERENCES freshdesk.Contacto(Id),
    Correo     NVARCHAR(320) NOT NULL,
    CONSTRAINT PK_freshdesk_ContactoCorreo PRIMARY KEY (ContactoId, Correo)
);
GO

IF OBJECT_ID('freshdesk.Etiqueta', 'U') IS NULL
CREATE TABLE freshdesk.Etiqueta (
    Id     INT           IDENTITY(1,1) NOT NULL CONSTRAINT PK_freshdesk_Etiqueta PRIMARY KEY,
    Nombre NVARCHAR(100) NOT NULL
);
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'UX_freshdesk_Etiqueta_Nombre' AND object_id = OBJECT_ID('freshdesk.Etiqueta'))
    CREATE UNIQUE INDEX UX_freshdesk_Etiqueta_Nombre ON freshdesk.Etiqueta(Nombre);
GO

IF OBJECT_ID('freshdesk.TicketEtiqueta', 'U') IS NULL
CREATE TABLE freshdesk.TicketEtiqueta (
    TicketId   BIGINT       NOT NULL CONSTRAINT FK_freshdesk_TicketEtiqueta_Ticket REFERENCES freshdesk.Ticket(Id),
    EtiquetaId INT          NOT NULL CONSTRAINT FK_freshdesk_TicketEtiqueta_Etiqueta REFERENCES freshdesk.Etiqueta(Id),
    CreadoEn   DATETIME2(3) NOT NULL CONSTRAINT DF_freshdesk_TicketEtiqueta_Creado DEFAULT SYSUTCDATETIME(),
    CONSTRAINT PK_freshdesk_TicketEtiqueta PRIMARY KEY (TicketId, EtiquetaId)
);
GO

IF OBJECT_ID('freshdesk.TicketCorreo', 'U') IS NULL
CREATE TABLE freshdesk.TicketCorreo (
    TicketId BIGINT       NOT NULL CONSTRAINT FK_freshdesk_TicketCorreo_Ticket REFERENCES freshdesk.Ticket(Id),
    Correo   NVARCHAR(320) NOT NULL,
    Tipo     NVARCHAR(10)  NOT NULL CONSTRAINT CK_freshdesk_TicketCorreo_Tipo
                           CHECK (Tipo IN ('Para','Copia')),
    CONSTRAINT PK_freshdesk_TicketCorreo PRIMARY KEY (TicketId, Correo, Tipo)
);
GO

IF OBJECT_ID('freshdesk.TicketPendiente', 'U') IS NULL
CREATE TABLE freshdesk.TicketPendiente (
    TicketId BIGINT       NOT NULL CONSTRAINT PK_freshdesk_TicketPendiente PRIMARY KEY
                          CONSTRAINT FK_freshdesk_TicketPendiente_Ticket REFERENCES freshdesk.Ticket(Id),
    Motivo   NVARCHAR(500) NULL,
    Fecha    DATETIME2(3) NOT NULL CONSTRAINT DF_freshdesk_TicketPendiente_Fecha DEFAULT SYSUTCDATETIME()
);
GO

-- Catálogos fijos. Si la cuenta tiene estados personalizados, agregarlos acá:
-- los que no están en el catálogo se guardan con EstadoId = 0.
MERGE freshdesk.EstadoTicket AS t
USING (VALUES
    (0, N'Desconocido', 0, 0),
    (2, N'Abierto',     0, 2),
    (3, N'Pendiente',   0, 3),
    (4, N'Resuelto',    1, 4),
    (5, N'Cerrado',     1, 5),
    (8, N'Asignado',    0, 8)
) AS s(Id, Nombre, EsFinal, Orden)
ON t.Id = s.Id
WHEN MATCHED THEN UPDATE SET Nombre = s.Nombre, EsFinal = s.EsFinal, Orden = s.Orden
WHEN NOT MATCHED THEN INSERT (Id, Nombre, EsFinal, Orden) VALUES (s.Id, s.Nombre, s.EsFinal, s.Orden);
GO

MERGE freshdesk.PrioridadTicket AS t
USING (VALUES
    (1, N'Baja',   1),
    (2, N'Media',  2),
    (3, N'Alta',   3),
    (4, N'Urgente',4)
) AS s(Id, Nombre, Orden)
ON t.Id = s.Id
WHEN MATCHED THEN UPDATE SET Nombre = s.Nombre, Orden = s.Orden
WHEN NOT MATCHED THEN INSERT (Id, Nombre, Orden) VALUES (s.Id, s.Nombre, s.Orden);
GO

IF COL_LENGTH(N'freshdesk.Ticket', N'EstadoApi') IS NULL
    ALTER TABLE freshdesk.Ticket ADD EstadoApi TINYINT NULL;
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes
               WHERE object_id = OBJECT_ID('freshdesk.Ticket')
                 AND name = 'IX_freshdesk_Ticket_FechaCreacion')
    CREATE INDEX IX_freshdesk_Ticket_FechaCreacion
        ON freshdesk.Ticket (FechaCreacion)
        INCLUDE (EstadoId);
GO

-- Índices de apoyo para las claves foráneas y la carga incremental
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_freshdesk_Contacto_Empresa'
               AND object_id = OBJECT_ID('freshdesk.Contacto'))
    CREATE INDEX IX_freshdesk_Contacto_Empresa ON freshdesk.Contacto (EmpresaId);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_freshdesk_Conversacion_FechaImportacion'
               AND object_id = OBJECT_ID('freshdesk.Conversacion'))
    CREATE INDEX IX_freshdesk_Conversacion_FechaImportacion ON freshdesk.Conversacion (FechaImportacion);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_freshdesk_Ticket_Prioridad'
               AND object_id = OBJECT_ID('freshdesk.Ticket'))
    CREATE INDEX IX_freshdesk_Ticket_Prioridad ON freshdesk.Ticket (PrioridadId);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_freshdesk_TicketEtiqueta_Etiqueta'
               AND object_id = OBJECT_ID('freshdesk.TicketEtiqueta'))
    CREATE INDEX IX_freshdesk_TicketEtiqueta_Etiqueta ON freshdesk.TicketEtiqueta (EtiquetaId);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_freshdesk_TicketEvento_Estado'
               AND object_id = OBJECT_ID('freshdesk.TicketEvento'))
    CREATE INDEX IX_freshdesk_TicketEvento_Estado ON freshdesk.TicketEvento (EstadoId);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_freshdesk_TicketEvento_Prioridad'
               AND object_id = OBJECT_ID('freshdesk.TicketEvento'))
    CREATE INDEX IX_freshdesk_TicketEvento_Prioridad ON freshdesk.TicketEvento (PrioridadId);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_freshdesk_TicketEvento_Tecnico'
               AND object_id = OBJECT_ID('freshdesk.TicketEvento'))
    CREATE INDEX IX_freshdesk_TicketEvento_Tecnico ON freshdesk.TicketEvento (TecnicoId);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_freshdesk_TicketEvento_Grupo'
               AND object_id = OBJECT_ID('freshdesk.TicketEvento'))
    CREATE INDEX IX_freshdesk_TicketEvento_Grupo ON freshdesk.TicketEvento (GrupoId);
GO

-- ============================================================================
-- 2. Cursor, reintentos, consumo y cuota de la API
-- ============================================================================
IF OBJECT_ID(N'freshdesk.CursorImportacion', N'U') IS NULL
CREATE TABLE freshdesk.CursorImportacion (
    Nombre        VARCHAR(50)  NOT NULL CONSTRAINT PK_freshdesk_CursorImportacion PRIMARY KEY,
    Valor         DATETIME2(3) NOT NULL,
    ActualizadoEn DATETIME2(3) NOT NULL CONSTRAINT DF_freshdesk_CursorImportacion_Act DEFAULT SYSUTCDATETIME()
);
GO

IF OBJECT_ID(N'freshdesk.TicketReintento', N'U') IS NULL
CREATE TABLE freshdesk.TicketReintento (
    TicketId BIGINT       NOT NULL CONSTRAINT PK_freshdesk_TicketReintento PRIMARY KEY,
    Intentos INT          NOT NULL CONSTRAINT DF_freshdesk_TicketReintento_Int DEFAULT 1,
    Fecha    DATETIME2(3) NOT NULL CONSTRAINT DF_freshdesk_TicketReintento_Fecha DEFAULT SYSUTCDATETIME()
);
GO

IF OBJECT_ID(N'freshdesk.ConsumoApi', N'U') IS NULL
BEGIN
    CREATE TABLE freshdesk.ConsumoApi (
        Origen        NVARCHAR(50)  NOT NULL,
        FechaHora     DATETIME2(0)  NOT NULL,   -- minuto en UTC
        Proceso       NVARCHAR(100) NOT NULL,
        Requests      INT           NOT NULL
                      CONSTRAINT DF_freshdesk_ConsumoApi_Requests DEFAULT (0),
        ActualizadoEn DATETIME2(3)  NOT NULL
                      CONSTRAINT DF_freshdesk_ConsumoApi_ActualizadoEn
                      DEFAULT (SYSUTCDATETIME()),
        CONSTRAINT PK_freshdesk_ConsumoApi
            PRIMARY KEY CLUSTERED (Origen, FechaHora, Proceso)
    );
END;
GO

IF OBJECT_ID(N'freshdesk.CuotaApi', N'U') IS NULL
BEGIN
    CREATE TABLE freshdesk.CuotaApi (
        Id              TINYINT      NOT NULL
                        CONSTRAINT PK_freshdesk_CuotaApi PRIMARY KEY
                        CONSTRAINT CK_freshdesk_CuotaApi_Id CHECK (Id = 1),
        EstadoHttp      SMALLINT     NOT NULL,
        Total           INT          NULL,
        Restante        INT          NULL,
        Usado           INT          NULL,
        VentanaInicio   DATETIME2(0) NULL,       -- UTC
        VentanaFin      DATETIME2(0) NULL,       -- UTC
        ReintentarSeg   INT          NULL,       -- Retry-After de un 429
        Origen          NVARCHAR(50) NOT NULL,
        LeidoEn         DATETIME2(3) NOT NULL    -- UTC, momento de la respuesta
    );
END;
GO

-- ============================================================================
-- 3. Adjuntos
-- ============================================================================
IF SCHEMA_ID('observacion') IS NULL
    EXEC('CREATE SCHEMA observacion');
GO

IF OBJECT_ID('observacion.Archivo', 'U') IS NULL
CREATE TABLE observacion.Archivo (
    Id           BIGINT IDENTITY(1,1) NOT NULL CONSTRAINT PK_observacion_Archivo PRIMARY KEY,
    Nombre       NVARCHAR(300) NOT NULL,
    Tipo         VARCHAR(40)   NOT NULL,   -- imagen | pdf | log | traza | release
    Huella       CHAR(64)      NOT NULL,
    RefExterna   NVARCHAR(500) NULL,       -- freshdesk:<ticket>:<attachment_id>
    Tamano       BIGINT        NULL,
    Fuente       VARCHAR(40)   NOT NULL,
    FechaCaptura DATETIME2(3)  NOT NULL CONSTRAINT DF_observacion_Archivo_Fecha DEFAULT SYSUTCDATETIME()
);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'UX_observacion_Archivo_Huella')
CREATE UNIQUE INDEX UX_observacion_Archivo_Huella ON observacion.Archivo(Huella);
GO

IF OBJECT_ID('observacion.ArchivoVinculo', 'U') IS NULL
CREATE TABLE observacion.ArchivoVinculo (
    ArchivoId    BIGINT        NOT NULL CONSTRAINT FK_observacion_ArchivoVinculo_Archivo REFERENCES observacion.Archivo(Id),
    EntidadTipo  VARCHAR(40)   NOT NULL CONSTRAINT CK_observacion_ArchivoVinculo_Tipo
                               CHECK (EntidadTipo IN (
                                   'ticket','pantalla','accion','accionversion','precondicion',
                                   'patron','diagnostico','experimento','evento','articulo')),
    EntidadId    BIGINT        NOT NULL,
    Rol          VARCHAR(20)   NOT NULL CONSTRAINT DF_observacion_ArchivoVinculo_Rol DEFAULT 'evidencia'
                               CONSTRAINT CK_observacion_ArchivoVinculo_Rol
                               CHECK (Rol IN ('evidencia','captura','log','diff','adjunto')),
    FechaAlta    DATETIME2(3)  NOT NULL CONSTRAINT DF_observacion_ArchivoVinculo_Alta DEFAULT SYSUTCDATETIME(),
    CONSTRAINT PK_observacion_ArchivoVinculo PRIMARY KEY (ArchivoId, EntidadTipo, EntidadId, Rol)
);
GO
IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_observacion_ArchivoVinculo_Entidad')
CREATE INDEX IX_observacion_ArchivoVinculo_Entidad ON observacion.ArchivoVinculo(EntidadTipo, EntidadId);
GO

IF COL_LENGTH('observacion.Archivo', 'Contenedor') IS NULL
    ALTER TABLE observacion.Archivo ADD Contenedor VARCHAR(63) NULL;
GO

IF COL_LENGTH('observacion.Archivo', 'Ruta') IS NULL
    ALTER TABLE observacion.Archivo ADD Ruta NVARCHAR(500) NULL;
GO

IF COL_LENGTH('observacion.Archivo', 'MimeType') IS NULL
    ALTER TABLE observacion.Archivo ADD MimeType VARCHAR(100) NULL;
GO

IF COL_LENGTH('observacion.Archivo', 'HashContenido') IS NULL
    ALTER TABLE observacion.Archivo ADD HashContenido CHAR(64) NULL;
GO

IF COL_LENGTH('observacion.Archivo', 'EstadoDescarga') IS NULL
    ALTER TABLE observacion.Archivo ADD EstadoDescarga VARCHAR(20) NOT NULL
        CONSTRAINT DF_observacion_Archivo_EstadoDescarga DEFAULT 'pendiente';
GO

IF NOT EXISTS (
    SELECT 1 FROM sys.check_constraints
    WHERE name = 'CK_observacion_Archivo_EstadoDescarga'
      AND parent_object_id = OBJECT_ID('observacion.Archivo')
)
    ALTER TABLE observacion.Archivo ADD CONSTRAINT CK_observacion_Archivo_EstadoDescarga
        CHECK (EstadoDescarga IN ('pendiente','ok','sin_permiso','error','saltado'));
GO

IF COL_LENGTH('observacion.Archivo', 'Intentos') IS NULL
    ALTER TABLE observacion.Archivo ADD Intentos INT NOT NULL
        CONSTRAINT DF_observacion_Archivo_Intentos DEFAULT 0;
GO

IF COL_LENGTH('observacion.Archivo', 'UltimoError') IS NULL
    ALTER TABLE observacion.Archivo ADD UltimoError NVARCHAR(400) NULL;
GO

IF COL_LENGTH('observacion.Archivo', 'FechaDescarga') IS NULL
    ALTER TABLE observacion.Archivo ADD FechaDescarga DATETIME2(3) NULL;
GO

-- Datos opcionales de la evidencia; los completan otros procesos.
IF COL_LENGTH('observacion.Archivo', 'ProductoId') IS NULL
    ALTER TABLE observacion.Archivo ADD ProductoId INT NULL, Version VARCHAR(20) NULL, Uso NVARCHAR(500) NULL;
GO

IF NOT EXISTS (SELECT 1 FROM sys.indexes WHERE name = 'IX_observacion_Archivo_RefExterna'
               AND object_id = OBJECT_ID('observacion.Archivo'))
    CREATE INDEX IX_observacion_Archivo_RefExterna ON observacion.Archivo (RefExterna);
GO

-- Cola de trabajo: los pendientes son pocos, el indice filtrado es barato.
IF NOT EXISTS (SELECT 1 FROM sys.indexes
               WHERE name = 'IX_observacion_Archivo_Estado'
                 AND object_id = OBJECT_ID('observacion.Archivo'))
    CREATE INDEX IX_observacion_Archivo_Estado
        ON observacion.Archivo (EstadoDescarga)
        INCLUDE (Fuente, FechaCaptura)
        WHERE EstadoDescarga = 'pendiente';
GO

-- ----------------------------------------------------------------------------
-- Texto extraido (1:1 con el archivo)
--    `Metodo`: pdf | docx | xlsx | texto | ocr | zip | ninguno
-- ----------------------------------------------------------------------------
IF OBJECT_ID('observacion.ArchivoTexto', 'U') IS NULL
CREATE TABLE observacion.ArchivoTexto
(
    ArchivoId       BIGINT        NOT NULL
                    CONSTRAINT PK_observacion_ArchivoTexto PRIMARY KEY
                    CONSTRAINT FK_observacion_ArchivoTexto_Archivo
                    REFERENCES observacion.Archivo (Id),
    Metodo          VARCHAR(20)   NOT NULL,
    Caracteres      INT           NULL,
    Paginas         INT           NULL,
    Texto           NVARCHAR(MAX) NULL,
    HuellaTexto     CHAR(64)      NOT NULL,
    FechaExtraccion DATETIME2(3)  NOT NULL
                    CONSTRAINT DF_observacion_ArchivoTexto_Fecha DEFAULT (SYSUTCDATETIME())
);
GO

-- ----------------------------------------------------------------------------
-- Fragmentos + vector, para el retrieval del chat cuando el texto es largo
-- ----------------------------------------------------------------------------
IF OBJECT_ID('observacion.ArchivoFragmento', 'U') IS NULL
CREATE TABLE observacion.ArchivoFragmento
(
    Id              BIGINT        IDENTITY(1,1) NOT NULL
                    CONSTRAINT PK_observacion_ArchivoFragmento PRIMARY KEY,
    ArchivoId       BIGINT        NOT NULL
                    CONSTRAINT FK_observacion_ArchivoFragmento_Archivo
                    REFERENCES observacion.Archivo (Id),
    Orden           INT           NOT NULL,
    Texto           NVARCHAR(2000) NOT NULL,
    Modelo          VARCHAR(100)  NULL,
    Dimension       INT           NULL,
    Vector          VECTOR(768)   NULL,
    HuellaTexto     CHAR(64)      NOT NULL,
    FechaGeneracion DATETIME2(3)  NOT NULL
                    CONSTRAINT DF_observacion_ArchivoFragmento_Fecha DEFAULT (SYSUTCDATETIME()),
    CONSTRAINT UX_observacion_ArchivoFragmento UNIQUE (ArchivoId, Orden)
);
GO

-- ============================================================================
-- 4. Vectores de contexto de tickets
-- ============================================================================
IF OBJECT_ID('observacion.Vectorizacion', 'U') IS NULL
CREATE TABLE observacion.Vectorizacion (
    Id              BIGINT IDENTITY(1,1) NOT NULL
                    CONSTRAINT PK_observacion_Vectorizacion PRIMARY KEY,
    TicketId        BIGINT       NOT NULL
                    CONSTRAINT FK_observacion_Vectorizacion_Ticket
                    REFERENCES freshdesk.Ticket(Id),
    Modelo          VARCHAR(100) NOT NULL,
    Dimension       INT          NOT NULL,
    Vector          VECTOR(768)  NOT NULL,
    HuellaTexto     CHAR(64)     NOT NULL,
    FechaGeneracion DATETIME2(3) NOT NULL
                    CONSTRAINT DF_observacion_Vectorizacion_Fecha
                    DEFAULT SYSUTCDATETIME()
);
GO

IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE name = 'UX_observacion_Vectorizacion'
      AND object_id = OBJECT_ID('observacion.Vectorizacion')
)
CREATE UNIQUE INDEX UX_observacion_Vectorizacion
    ON observacion.Vectorizacion(TicketId, Modelo);
GO

IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE name = 'IX_observacion_Vectorizacion_Modelo'
      AND object_id = OBJECT_ID('observacion.Vectorizacion')
)
CREATE INDEX IX_observacion_Vectorizacion_Modelo
    ON observacion.Vectorizacion(Modelo, Dimension);
GO

IF NOT EXISTS (
    SELECT 1 FROM sys.indexes
    WHERE name = N'IX_observacion_Vectorizacion_Fecha'
      AND object_id = OBJECT_ID(N'observacion.Vectorizacion')
)
    CREATE NONCLUSTERED INDEX IX_observacion_Vectorizacion_Fecha
        ON observacion.Vectorizacion(FechaGeneracion);
GO
