import hashlib
import os
import sqlite3
from datetime import datetime
import tkinter as tk
from tkinter import messagebox, ttk

DB_NAME = "flota_reservas.db"
MAX_INTENTOS = 3
ESTADOS_VEHICULO = ("Disponible", "En mantención", "Ocupado")


def hash_password(password: str, salt: bytes | None = None) -> str:
    if salt is None:
        salt = os.urandom(16)
    pwd_hash = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 100_000)
    return f"{salt.hex()}:{pwd_hash.hex()}"


def verify_password(password: str, stored_value: str) -> bool:
    try:
        salt_hex, hash_hex = stored_value.split(":")
        salt = bytes.fromhex(salt_hex)
        expected_hash = bytes.fromhex(hash_hex)
        actual_hash = hashlib.pbkdf2_hmac("sha256", password.encode("utf-8"), salt, 100_000)
        return actual_hash == expected_hash
    except ValueError:
        return False


def format_availability_info(estado: str, fecha_fin: str | None) -> str:
    if estado == "En mantención":
        return "No disponible (En mantención)"
    if estado != "Ocupado" or not fecha_fin:
        return "Disponible ahora"
    try:
        fin_date = datetime.strptime(fecha_fin, "%Y-%m-%d").date()
        hoy = datetime.now().date()
        dias_restantes = (fin_date - hoy).days

        if dias_restantes > 1:
            return f"En {dias_restantes} días (desde {fecha_fin})"
        if dias_restantes == 1:
            return f"En 1 día (desde {fecha_fin})"
        if dias_restantes == 0:
            return f"Hoy al finalizar ({fecha_fin})"
        return f"Plazo vencido ({fecha_fin}) — marcar completada"
    except ValueError:
        return f"Hasta {fecha_fin}"


class DatabaseManager:
    def __init__(self, db_name=DB_NAME):
        self.conn = sqlite3.connect(db_name)
        self.conn.execute("PRAGMA foreign_keys = ON;")
        self.create_tables()
        self.seed_users()
        self.seed_vehicles()
        self.sync_all_vehicle_states()

    def create_tables(self):
        with self.conn:
            self.conn.execute("""
                CREATE TABLE IF NOT EXISTS usuarios (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    usuario TEXT NOT NULL UNIQUE,
                    password_hash TEXT NOT NULL,
                    rol TEXT NOT NULL DEFAULT 'Operador'
                );
            """)
            self.conn.execute("""
                CREATE TABLE IF NOT EXISTS vehiculos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    patente TEXT NOT NULL UNIQUE,
                    modelo TEXT NOT NULL,
                    tarifa_diaria REAL NOT NULL CHECK(tarifa_diaria > 0),
                    estado TEXT NOT NULL DEFAULT 'Disponible'
                );
            """)
            self.conn.execute("""
                CREATE TABLE IF NOT EXISTS reservas (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    vehiculo_id INTEGER NOT NULL,
                    solicitante TEXT NOT NULL,
                    departamento TEXT NOT NULL,
                    fecha_inicio TEXT NOT NULL,
                    fecha_fin TEXT NOT NULL,
                    dias INTEGER NOT NULL CHECK(dias > 0),
                    total REAL NOT NULL CHECK(total >= 0),
                    estado TEXT NOT NULL DEFAULT 'Activa',
                    creado_en TEXT NOT NULL,
                    FOREIGN KEY (vehiculo_id) REFERENCES vehiculos(id)
                );
            """)

    def seed_users(self):
        cursor = self.conn.cursor()
        count = cursor.execute("SELECT COUNT(*) FROM usuarios").fetchone()[0]
        if count == 0:
            default_users = [
                ("admin", hash_password("admin123"), "Admin"),
                ("operador", hash_password("user123"), "Operador"),
            ]
            with self.conn:
                cursor.executemany(
                    "INSERT INTO usuarios (usuario, password_hash, rol) VALUES (?, ?, ?)",
                    default_users,
                )

    def authenticate_user(self, usuario: str, password: str):
        row = self.conn.execute(
            "SELECT id, usuario, password_hash, rol FROM usuarios WHERE usuario = ?",
            (usuario.strip(),),
        ).fetchone()
        if row and verify_password(password, row[2]):
            return {"id": row[0], "usuario": row[1], "rol": row[3]}
        return None

    def seed_vehicles(self):
        cursor = self.conn.cursor()
        count = cursor.execute("SELECT COUNT(*) FROM vehiculos").fetchone()[0]
        if count == 0:
            sample_cars = [
                ("ABCD12", "Toyota Hilux 4x4", 55000.0, "Disponible"),
                ("EFGH34", "Hyundai Accent", 32000.0, "Disponible"),
                ("IJKL56", "Nissan NP300", 52000.0, "Disponible"),
                ("MNOP78", "Suzuki Baleno", 30000.0, "Disponible"),
            ]
            with self.conn:
                cursor.executemany(
                    "INSERT INTO vehiculos (patente, modelo, tarifa_diaria, estado) VALUES (?, ?, ?, ?)",
                    sample_cars,
                )

    def get_active_reservation_for_vehicle(self, vehiculo_id: int):
        return self.conn.execute(
            """
            SELECT id, solicitante, fecha_inicio, fecha_fin
            FROM reservas
            WHERE vehiculo_id = ? AND estado = 'Activa'
            ORDER BY fecha_fin DESC, id DESC
            LIMIT 1
            """,
            (vehiculo_id,),
        ).fetchone()

    def sync_vehicle_state(self, vehiculo_id: int):
        row = self.conn.execute("SELECT estado FROM vehiculos WHERE id = ?", (vehiculo_id,)).fetchone()
        if not row:
            return
        estado_actual = row[0]
        activa = self.get_active_reservation_for_vehicle(vehiculo_id)

        if activa:
            nuevo_estado = "Ocupado"
        elif estado_actual == "Ocupado":
            nuevo_estado = "Disponible"
        else:
            nuevo_estado = estado_actual

        if nuevo_estado != estado_actual:
            with self.conn:
                self.conn.execute(
                    "UPDATE vehiculos SET estado = ? WHERE id = ?",
                    (nuevo_estado, vehiculo_id),
                )

    def sync_all_vehicle_states(self):
        vehicle_ids = [row[0] for row in self.conn.execute("SELECT id FROM vehiculos").fetchall()]
        for v_id in vehicle_ids:
            self.sync_vehicle_state(v_id)

    def get_vehicles_with_availability(self):
        rows = self.conn.execute(
            "SELECT id, patente, modelo, tarifa_diaria, estado FROM vehiculos ORDER BY modelo"
        ).fetchall()
        result = []
        for v_id, patente, modelo, tarifa, estado in rows:
            activa = self.get_active_reservation_for_vehicle(v_id)
            fecha_fin = activa[3] if activa else None
            disponibilidad = format_availability_info(estado, fecha_fin)
            result.append((v_id, patente, modelo, tarifa, estado, disponibilidad, fecha_fin))
        return result

    def add_vehicle(self, patente, modelo, tarifa_diaria):
        with self.conn:
            self.conn.execute(
                "INSERT INTO vehiculos (patente, modelo, tarifa_diaria, estado) VALUES (?, ?, ?, 'Disponible')",
                (patente.upper().strip(), modelo.strip(), tarifa_diaria),
            )

    def update_vehicle_status(self, vehiculo_id: int, nuevo_estado: str):
        with self.conn:
            self.conn.execute(
                "UPDATE vehiculos SET estado = ? WHERE id = ?",
                (nuevo_estado, vehiculo_id),
            )

    def create_reservation(self, vehiculo_id, solicitante, departamento, fecha_inicio, fecha_fin, dias, total):
        creado_en = datetime.now().strftime("%Y-%m-%d %H:%M")
        with self.conn:
            self.conn.execute(
                """
                INSERT INTO reservas (
                    vehiculo_id, solicitante, departamento, fecha_inicio, fecha_fin,
                    dias, total, estado, creado_en
                ) VALUES (?, ?, ?, ?, ?, ?, ?, 'Activa', ?)
                """,
                (
                    vehiculo_id,
                    solicitante.strip(),
                    departamento.strip(),
                    fecha_inicio,
                    fecha_fin,
                    dias,
                    total,
                    creado_en,
                ),
            )
            self.conn.execute(
                "UPDATE vehiculos SET estado = 'Ocupado' WHERE id = ?",
                (vehiculo_id,),
            )

    def get_reservations(self, estado_filtro="Todas"):
        base_query = """
            SELECT
                r.id,
                r.vehiculo_id,
                v.patente || ' - ' || v.modelo AS vehiculo,
                r.solicitante,
                r.departamento,
                r.fecha_inicio,
                r.fecha_fin,
                r.dias,
                r.total,
                r.estado
            FROM reservas r
            JOIN vehiculos v ON r.vehiculo_id = v.id
        """
        if estado_filtro and estado_filtro != "Todas":
            return self.conn.execute(
                base_query + " WHERE r.estado = ? ORDER BY r.id DESC",
                (estado_filtro,),
            ).fetchall()
        return self.conn.execute(base_query + " ORDER BY r.id DESC").fetchall()

    def update_reservation_status(self, reserva_id, vehiculo_id, nuevo_estado):
        with self.conn:
            self.conn.execute(
                "UPDATE reservas SET estado = ? WHERE id = ?",
                (nuevo_estado, reserva_id),
            )
        self.sync_vehicle_state(vehiculo_id)


class LoginFrame(ttk.Frame):
    def __init__(self, parent, db: DatabaseManager, on_success, on_exit):
        super().__init__(parent, padding=24)
        self.db = db
        self.on_success = on_success
        self.on_exit = on_exit
        self.intentos_fallidos = 0

        self._build_ui()
        self.entry_usuario.focus_set()

    def _build_ui(self):
        self.pack(fill="both", expand=True)

        ttk.Label(self, text="Acceso al Sistema", font=("Segoe UI", 15, "bold")).pack(anchor="w", pady=(0, 14))

        ttk.Label(self, text="Usuario:").pack(anchor="w")
        self.entry_usuario = ttk.Entry(self, width=36)
        self.entry_usuario.pack(fill="x", pady=(2, 10))
        self.entry_usuario.bind("<Return>", lambda _e: self.entry_password.focus_set())

        ttk.Label(self, text="Contraseña:").pack(anchor="w")
        self.entry_password = ttk.Entry(self, show="*", width=36)
        self.entry_password.pack(fill="x", pady=(2, 10))
        self.entry_password.bind("<Return>", lambda _e: self.handle_login())

        self.lbl_notificacion = tk.Label(
            self,
            text=f"Intentos fallidos: 0/{MAX_INTENTOS} (Restantes: {MAX_INTENTOS})",
            font=("Segoe UI", 9, "bold"),
            fg="#1f4e79",
            anchor="w",
        )
        self.lbl_notificacion.pack(fill="x", pady=(4, 16))

        btn_row = ttk.Frame(self)
        btn_row.pack(fill="x")
        ttk.Button(btn_row, text="Salir", command=self.on_exit).pack(side="right")
        self.btn_ingresar = ttk.Button(btn_row, text="Ingresar", command=self.handle_login)
        self.btn_ingresar.pack(side="right", padx=(0, 8))

    def _actualizar_notificacion(self, mensaje_extra=""):
        restantes = max(0, MAX_INTENTOS - self.intentos_fallidos)
        color = "#b00020" if self.intentos_fallidos > 0 else "#1f4e79"
        base = f"Intentos fallidos: {self.intentos_fallidos}/{MAX_INTENTOS} (Restantes: {restantes})"
        texto = f"{base} — {mensaje_extra}" if mensaje_extra else base
        self.lbl_notificacion.config(text=texto, fg=color)

    def handle_login(self):
        usuario = self.entry_usuario.get().strip()
        password = self.entry_password.get()

        if not usuario or not password:
            messagebox.showwarning("Campos incompletos", "Ingresa tu usuario y contraseña.", parent=self)
            self.lbl_notificacion.config(text="Notificación: completa usuario y contraseña.", fg="#b00020")
            return

        user_data = self.db.authenticate_user(usuario, password)
        if user_data:
            messagebox.showinfo(
                "Bienvenido",
                f"Sesión iniciada como {user_data['usuario']} ({user_data['rol']}).",
                parent=self,
            )
            self.on_success(user_data)
            return

        self.intentos_fallidos += 1
        self.entry_password.delete(0, tk.END)

        if self.intentos_fallidos >= MAX_INTENTOS:
            self._actualizar_notificacion("Límite alcanzado. Acceso bloqueado.")
            messagebox.showerror(
                "Acceso bloqueado",
                f"Has superado el máximo de {MAX_INTENTOS} intentos permitidos. El programa se cerrará.",
                parent=self,
            )
            self.on_exit()
        else:
            self._actualizar_notificacion("Credenciales incorrectas.")
            restantes = MAX_INTENTOS - self.intentos_fallidos
            messagebox.showwarning(
                "Error de autenticación",
                f"Usuario o contraseña incorrectos.\nIntento {self.intentos_fallidos} de {MAX_INTENTOS}. Te quedan {restantes}.",
                parent=self,
            )


class CarReservationApp:
    def __init__(self, root):
        self.root = root
        self.root.title("Iniciar Sesión - Flota Corporativa")
        self.root.geometry("420x280")
        self.root.resizable(False, False)
        self.root.protocol("WM_DELETE_WINDOW", self._exit_app)

        self.db = DatabaseManager()
        self.vehicle_map = {}
        self.reserva_vehiculo_map = {}
        self.current_user = None

        self._configure_styles()
        self.show_login()

    def _is_admin(self) -> bool:
        return bool(self.current_user and self.current_user.get("rol") == "Admin")

    def _clear_root(self):
        for widget in self.root.winfo_children():
            widget.destroy()

    def show_login(self):
        self.current_user = None
        self._clear_root()
        self.root.title("Iniciar Sesión - Flota Corporativa")
        self.root.minsize(0, 0)
        self.root.geometry("420x280")
        self.root.resizable(False, False)
        LoginFrame(self.root, self.db, self._on_login_success, self._exit_app)

    def _on_login_success(self, user_data):
        self.current_user = user_data
        self._clear_root()
        self.root.title("Sistema de Reserva de Vehículos Corporativos")
        self.root.geometry("1140x660")
        self.root.resizable(True, True)
        self.root.minsize(980, 580)
        self.db.sync_all_vehicle_states()
        self._build_ui()
        self.lbl_usuario.config(text=f"Usuario: {user_data['usuario']} ({user_data['rol']})")
        self._apply_role_permissions()
        self.refresh_vehicles()
        self.refresh_reservations()

    def _exit_app(self):
        try:
            self.root.quit()
        except tk.TclError:
            pass
        try:
            self.root.destroy()
        except tk.TclError:
            pass

    def _configure_styles(self):
        style = ttk.Style(self.root)
        style.theme_use("clam")
        style.configure("Title.TLabel", font=("Segoe UI", 15, "bold"))
        style.configure("Section.TLabelframe.Label", font=("Segoe UI", 10, "bold"))
        style.configure("Treeview.Heading", font=("Segoe UI", 10, "bold"))
        style.configure("Treeview", rowheight=26, font=("Segoe UI", 9))

    def _build_ui(self):
        header = ttk.Frame(self.root, padding=(16, 12, 16, 6))
        header.pack(fill="x")
        ttk.Label(header, text="Reserva de Autos Corporativos", style="Title.TLabel").pack(side="left")

        session_box = ttk.Frame(header)
        session_box.pack(side="right")
        self.lbl_usuario = ttk.Label(session_box, text="Usuario: -", font=("Segoe UI", 9, "bold"))
        self.lbl_usuario.pack(side="left", padx=(0, 10))
        ttk.Button(session_box, text="Cerrar sesión", command=self.show_login).pack(side="left")

        notebook = ttk.Notebook(self.root, padding=10)
        notebook.pack(fill="both", expand=True)

        self.tab_reservas = ttk.Frame(notebook, padding=10)
        self.tab_flota_admin = ttk.Frame(notebook, padding=10)

        notebook.add(self.tab_reservas, text="Reservas")
        notebook.add(self.tab_flota_admin, text="Gestión de Flota (Admin)")

        self._build_reservations_tab()
        self._build_fleet_admin_tab()

    def _apply_role_permissions(self):
        es_admin = self._is_admin()
        state = "normal" if es_admin else "disabled"
        combo_state = "readonly" if es_admin else "disabled"

        for widget in (
            self.entry_patente,
            self.entry_modelo,
            self.entry_tarifa,
            self.btn_guardar_vehiculo,
            self.btn_actualizar_estado,
        ):
            widget.configure(state=state)
        self.combo_estado_vehiculo.configure(state=combo_state)

        if es_admin:
            self.lbl_permiso_admin.config(
                text="Modo Administrador: puedes agregar autos y cambiar su estado (incluyendo 'En mantención').",
                fg="#1b6e2f",
            )
        else:
            self.lbl_permiso_admin.config(
                text="Acceso restringido: solo un usuario con rol Admin puede agregar autos o cambiar su estado.",
                fg="#b00020",
            )

    def _build_reservations_tab(self):
        form_frame = ttk.LabelFrame(self.tab_reservas, text="Nueva Reserva", padding=12, style="Section.TLabelframe")
        form_frame.pack(fill="x", pady=(0, 10))

        # Fila 1
        ttk.Label(form_frame, text="Vehículo:").grid(row=0, column=0, sticky="w", padx=(0, 6), pady=4)
        self.combo_vehiculo = ttk.Combobox(form_frame, state="readonly", width=46)
        self.combo_vehiculo.grid(row=0, column=1, sticky="w", padx=(0, 16), pady=4)
        self.combo_vehiculo.bind("<<ComboboxSelected>>", self.calculate_preview)

        ttk.Label(form_frame, text="Solicitante:").grid(row=0, column=2, sticky="w", padx=(0, 6), pady=4)
        self.entry_solicitante = ttk.Entry(form_frame, width=24)
        self.entry_solicitante.grid(row=0, column=3, sticky="w", padx=(0, 16), pady=4)

        ttk.Label(form_frame, text="Área / Depto:").grid(row=0, column=4, sticky="w", padx=(0, 6), pady=4)
        self.entry_depto = ttk.Entry(form_frame, width=18)
        self.entry_depto.grid(row=0, column=5, sticky="w", pady=4)

        # Fila 2
        ttk.Label(form_frame, text="Fecha Inicio (YYYY-MM-DD):").grid(row=1, column=0, sticky="w", padx=(0, 6), pady=4)
        self.entry_inicio = ttk.Entry(form_frame, width=18)
        self.entry_inicio.grid(row=1, column=1, sticky="w", padx=(0, 16), pady=4)
        self.entry_inicio.insert(0, datetime.now().strftime("%Y-%m-%d"))
        self.entry_inicio.bind("<KeyRelease>", self.calculate_preview)

        ttk.Label(form_frame, text="Fecha Fin (YYYY-MM-DD):").grid(row=1, column=2, sticky="w", padx=(0, 6), pady=4)
        self.entry_fin = ttk.Entry(form_frame, width=18)
        self.entry_fin.grid(row=1, column=3, sticky="w", padx=(0, 16), pady=4)
        self.entry_fin.insert(0, datetime.now().strftime("%Y-%m-%d"))
        self.entry_fin.bind("<KeyRelease>", self.calculate_preview)

        self.lbl_resumen = ttk.Label(form_frame, text="Días: 1 | Total: $0", font=("Segoe UI", 10, "bold"))
        self.lbl_resumen.grid(row=1, column=4, columnspan=2, sticky="w", pady=4)

        # Fila 3: disponibilidad del auto seleccionado
        self.lbl_disponibilidad_auto = tk.Label(
            form_frame,
            text="Disponibilidad: -",
            font=("Segoe UI", 9, "bold"),
            fg="#1f4e79",
        )
        self.lbl_disponibilidad_auto.grid(row=2, column=0, columnspan=4, sticky="w", pady=(6, 0))

        btn_frame = ttk.Frame(form_frame)
        btn_frame.grid(row=2, column=4, columnspan=2, sticky="e", pady=(6, 0))
        ttk.Button(btn_frame, text="Limpiar", command=self.clear_reservation_form).pack(side="left", padx=(0, 8))
        ttk.Button(btn_frame, text="Registrar Reserva", command=self.handle_create_reservation).pack(side="left")

        # Filtros y acciones sobre tabla
        toolbar = ttk.Frame(self.tab_reservas)
        toolbar.pack(fill="x", pady=(0, 6))

        ttk.Label(toolbar, text="Filtrar estado:").pack(side="left", padx=(0, 6))
        self.combo_filtro = ttk.Combobox(
            toolbar,
            values=["Todas", "Activa", "Completada", "Cancelada"],
            state="readonly",
            width=15,
        )
        self.combo_filtro.set("Todas")
        self.combo_filtro.pack(side="left", padx=(0, 16))
        self.combo_filtro.bind("<<ComboboxSelected>>", lambda _e: self.refresh_reservations())

        ttk.Button(toolbar, text="Marcar Completada", command=lambda: self.change_selected_status("Completada")).pack(
            side="left", padx=(0, 8)
        )
        ttk.Button(toolbar, text="Cancelar Reserva", command=lambda: self.change_selected_status("Cancelada")).pack(
            side="left"
        )

        # Tabla de reservas
        columns = ("id", "vehiculo", "solicitante", "departamento", "inicio", "fin", "dias", "total", "estado")
        self.tree_reservas = ttk.Treeview(self.tab_reservas, columns=columns, show="headings")

        headings = {
            "id": ("ID", 50, "center"),
            "vehiculo": ("Vehículo", 220, "w"),
            "solicitante": ("Solicitante", 160, "w"),
            "departamento": ("Departamento", 130, "w"),
            "inicio": ("Inicio", 100, "center"),
            "fin": ("Fin", 100, "center"),
            "dias": ("Días", 60, "center"),
            "total": ("Total", 100, "e"),
            "estado": ("Estado", 100, "center"),
        }
        for col, (text, width, anchor) in headings.items():
            self.tree_reservas.heading(col, text=text)
            self.tree_reservas.column(col, width=width, anchor=anchor)

        scrollbar = ttk.Scrollbar(self.tab_reservas, orient="vertical", command=self.tree_reservas.yview)
        self.tree_reservas.configure(yscrollcommand=scrollbar.set)

        self.tree_reservas.pack(side="left", fill="both", expand=True)
        scrollbar.pack(side="right", fill="y")

    def _build_fleet_admin_tab(self):
        self.lbl_permiso_admin = tk.Label(
            self.tab_flota_admin,
            text="",
            font=("Segoe UI", 9, "bold"),
            anchor="w",
        )
        self.lbl_permiso_admin.pack(fill="x", pady=(0, 8))

        # Bloque 1: Agregar nuevo auto
        add_frame = ttk.LabelFrame(
            self.tab_flota_admin, text="Agregar Nuevo Vehículo", padding=12, style="Section.TLabelframe"
        )
        add_frame.pack(fill="x", pady=(0, 10))

        ttk.Label(add_frame, text="Patente:").grid(row=0, column=0, sticky="w", padx=(0, 6))
        self.entry_patente = ttk.Entry(add_frame, width=14)
        self.entry_patente.grid(row=0, column=1, sticky="w", padx=(0, 16))

        ttk.Label(add_frame, text="Modelo:").grid(row=0, column=2, sticky="w", padx=(0, 6))
        self.entry_modelo = ttk.Entry(add_frame, width=28)
        self.entry_modelo.grid(row=0, column=3, sticky="w", padx=(0, 16))

        ttk.Label(add_frame, text="Tarifa Diaria ($):").grid(row=0, column=4, sticky="w", padx=(0, 6))
        self.entry_tarifa = ttk.Entry(add_frame, width=14)
        self.entry_tarifa.grid(row=0, column=5, sticky="w", padx=(0, 16))

        self.btn_guardar_vehiculo = ttk.Button(add_frame, text="Guardar Vehículo", command=self.handle_add_vehicle)
        self.btn_guardar_vehiculo.grid(row=0, column=6, sticky="w")

        # Bloque 2: Cambiar estado del vehículo seleccionado (incluye mantención)
        status_frame = ttk.LabelFrame(
            self.tab_flota_admin,
            text="Cambiar Estado de Vehículo Seleccionado",
            padding=12,
            style="Section.TLabelframe",
        )
        status_frame.pack(fill="x", pady=(0, 10))

        ttk.Label(status_frame, text="Nuevo Estado:").pack(side="left", padx=(0, 8))
        self.combo_estado_vehiculo = ttk.Combobox(
            status_frame,
            values=list(ESTADOS_VEHICULO),
            state="readonly",
            width=20,
        )
        self.combo_estado_vehiculo.set("En mantención")
        self.combo_estado_vehiculo.pack(side="left", padx=(0, 12))

        self.btn_actualizar_estado = ttk.Button(
            status_frame,
            text="Actualizar Estado",
            command=self.handle_change_vehicle_status,
        )
        self.btn_actualizar_estado.pack(side="left")

        # Tabla de vehículos
        v_cols = ("id", "patente", "modelo", "tarifa", "estado", "disponibilidad")
        self.tree_vehiculos = ttk.Treeview(self.tab_flota_admin, columns=v_cols, show="headings")
        for col, title, w, anc in [
            ("id", "ID", 60, "center"),
            ("patente", "Patente", 110, "center"),
            ("modelo", "Modelo", 240, "w"),
            ("tarifa", "Tarifa Diaria", 130, "e"),
            ("estado", "Estado", 130, "center"),
            ("disponibilidad", "Disponibilidad", 250, "w"),
        ]:
            self.tree_vehiculos.heading(col, text=title)
            self.tree_vehiculos.column(col, width=w, anchor=anc)

        self.tree_vehiculos.bind("<<TreeviewSelect>>", self._on_vehicle_row_selected)
        self.tree_vehiculos.pack(fill="both", expand=True)

    def _on_vehicle_row_selected(self, _event=None):
        selected = self.tree_vehiculos.selection()
        if not selected:
            return
        values = self.tree_vehiculos.item(selected[0], "values")
        estado_actual = values[4]
        if estado_actual in ESTADOS_VEHICULO:
            self.combo_estado_vehiculo.set(estado_actual)

    def _parse_dates_and_days(self):
        f_ini_str = self.entry_inicio.get().strip()
        f_fin_str = self.entry_fin.get().strip()
        f_ini = datetime.strptime(f_ini_str, "%Y-%m-%d").date()
        f_fin = datetime.strptime(f_fin_str, "%Y-%m-%d").date()
        if f_fin < f_ini:
            raise ValueError("La fecha de fin no puede ser anterior a la fecha de inicio.")
        dias = (f_fin - f_ini).days + 1
        return f_ini_str, f_fin_str, dias

    def _update_selected_vehicle_availability_label(self):
        selected_key = self.combo_vehiculo.get()
        info = self.vehicle_map.get(selected_key)
        if not info:
            self.lbl_disponibilidad_auto.config(text="Disponibilidad: -", fg="#1f4e79")
            return

        if info["estado"] == "Ocupado":
            self.lbl_disponibilidad_auto.config(
                text=f"Estado: OCUPADO — Disponible: {info['disponibilidad']}",
                fg="#b00020",
            )
        elif info["estado"] == "En mantención":
            self.lbl_disponibilidad_auto.config(
                text="Estado: EN MANTENCIÓN — No disponible para reservar",
                fg="#b00020",
            )
        else:
            self.lbl_disponibilidad_auto.config(
                text="Estado: DISPONIBLE — Listo para reservar",
                fg="#1b6e2f",
            )

    def calculate_preview(self, _event=None):
        self._update_selected_vehicle_availability_label()
        selected_key = self.combo_vehiculo.get()
        info = self.vehicle_map.get(selected_key)
        if not info:
            self.lbl_resumen.config(text="Días: - | Total: $0")
            return
        tarifa = info["tarifa"]
        try:
            _, _, dias = self._parse_dates_and_days()
            total = dias * tarifa
            self.lbl_resumen.config(text=f"Días: {dias} | Total: ${total:,.0f}")
        except ValueError:
            self.lbl_resumen.config(text="Revisar fechas (YYYY-MM-DD)")

    def refresh_vehicles(self):
        vehicles = self.db.get_vehicles_with_availability()
        prev_selected = self.combo_vehiculo.get()
        self.vehicle_map.clear()
        labels = []

        for item in self.tree_vehiculos.get_children():
            self.tree_vehiculos.delete(item)

        for v_id, patente, modelo, tarifa, estado, disponibilidad, fecha_fin in vehicles:
            label = f"{patente} - {modelo} [{estado}] (${tarifa:,.0f}/día)"
            self.vehicle_map[label] = {
                "id": v_id,
                "tarifa": tarifa,
                "estado": estado,
                "disponibilidad": disponibilidad,
                "fecha_fin": fecha_fin,
            }
            labels.append(label)
            self.tree_vehiculos.insert(
                "",
                "end",
                values=(v_id, patente, modelo, f"${tarifa:,.0f}", estado, disponibilidad),
            )

        self.combo_vehiculo["values"] = labels
        if prev_selected in labels:
            self.combo_vehiculo.set(prev_selected)
        elif labels:
            self.combo_vehiculo.current(0)
        self.calculate_preview()

    def refresh_reservations(self):
        for item in self.tree_reservas.get_children():
            self.tree_reservas.delete(item)
        self.reserva_vehiculo_map.clear()

        filtro = self.combo_filtro.get() or "Todas"
        for row in self.db.get_reservations(filtro):
            r_id, vehiculo_id, vehiculo, solicitante, depto, f_ini, f_fin, dias, total, estado = row
            item_id = self.tree_reservas.insert(
                "",
                "end",
                values=(r_id, vehiculo, solicitante, depto, f_ini, f_fin, dias, f"${total:,.0f}", estado),
            )
            self.reserva_vehiculo_map[item_id] = vehiculo_id

    def handle_create_reservation(self):
        key = self.combo_vehiculo.get()
        solicitante = self.entry_solicitante.get().strip()
        depto = self.entry_depto.get().strip()

        info = self.vehicle_map.get(key)
        if not info:
            messagebox.showwarning("Validación", "Selecciona un vehículo.")
            return

        if info["estado"] == "Ocupado":
            messagebox.showerror(
                "Vehículo ocupado",
                f"Este vehículo ya tiene una reserva activa y solo admite una reserva a la vez.\n"
                f"Estará disponible: {info['disponibilidad']}.",
            )
            return

        if info["estado"] == "En mantención":
            messagebox.showerror(
                "Vehículo en mantención",
                "Este vehículo está marcado como 'En mantención' y no se puede reservar en este momento.",
            )
            return

        if not solicitante or not depto:
            messagebox.showwarning("Validación", "Completa el solicitante y el área/departamento.")
            return

        try:
            f_ini_str, f_fin_str, dias = self._parse_dates_and_days()
        except ValueError as err:
            messagebox.showerror("Fecha inválida", f"{err}\nUsa el formato AAAA-MM-DD.")
            return

        total = dias * info["tarifa"]
        self.db.create_reservation(info["id"], solicitante, depto, f_ini_str, f_fin_str, dias, total)
        self.clear_reservation_form()
        self.refresh_vehicles()
        self.refresh_reservations()
        messagebox.showinfo("Éxito", "Reserva registrada. El vehículo ahora figura como Ocupado.")

    def clear_reservation_form(self):
        self.entry_solicitante.delete(0, tk.END)
        self.entry_depto.delete(0, tk.END)
        hoy = datetime.now().strftime("%Y-%m-%d")
        self.entry_inicio.delete(0, tk.END)
        self.entry_inicio.insert(0, hoy)
        self.entry_fin.delete(0, tk.END)
        self.entry_fin.insert(0, hoy)
        self.calculate_preview()

    def change_selected_status(self, nuevo_estado):
        selected = self.tree_reservas.selection()
        if not selected:
            messagebox.showwarning("Selección requerida", "Selecciona una reserva de la tabla.")
            return
        item_id = selected[0]
        values = self.tree_reservas.item(item_id, "values")
        reserva_id = values[0]
        vehiculo_id = self.reserva_vehiculo_map.get(item_id)
        if vehiculo_id is None:
            return
        self.db.update_reservation_status(reserva_id, vehiculo_id, nuevo_estado)
        self.refresh_vehicles()
        self.refresh_reservations()

    def handle_add_vehicle(self):
        if not self._is_admin():
            messagebox.showerror("Permiso denegado", "Solo los usuarios con rol Admin pueden agregar vehículos.")
            return

        patente = self.entry_patente.get().strip()
        modelo = self.entry_modelo.get().strip()
        tarifa_str = self.entry_tarifa.get().strip()

        if not patente or not modelo or not tarifa_str:
            messagebox.showwarning("Validación", "Completa patente, modelo y tarifa diaria.")
            return

        try:
            tarifa = float(tarifa_str)
            if tarifa <= 0:
                raise ValueError()
        except ValueError:
            messagebox.showerror("Tarifa inválida", "La tarifa diaria debe ser un número mayor que 0.")
            return

        try:
            self.db.add_vehicle(patente, modelo, tarifa)
        except sqlite3.IntegrityError:
            messagebox.showerror("Duplicado", "Ya existe un vehículo registrado con esa patente.")
            return

        self.entry_patente.delete(0, tk.END)
        self.entry_modelo.delete(0, tk.END)
        self.entry_tarifa.delete(0, tk.END)
        self.refresh_vehicles()
        messagebox.showinfo("Éxito", "Vehículo agregado a la flota.")

    def handle_change_vehicle_status(self):
        if not self._is_admin():
            messagebox.showerror(
                "Permiso denegado",
                "Solo los usuarios con rol Admin pueden cambiar el estado de los vehículos.",
            )
            return

        selected = self.tree_vehiculos.selection()
        if not selected:
            messagebox.showwarning("Selección requerida", "Selecciona un vehículo de la tabla.")
            return

        nuevo_estado = self.combo_estado_vehiculo.get()
        if nuevo_estado not in ESTADOS_VEHICULO:
            messagebox.showwarning("Estado inválido", "Selecciona un estado válido.")
            return

        values = self.tree_vehiculos.item(selected[0], "values")
        vehiculo_id = int(values[0])
        patente = values[1]
        reserva_activa = self.db.get_active_reservation_for_vehicle(vehiculo_id)

        if reserva_activa and nuevo_estado != "Ocupado":
            messagebox.showerror(
                "Reserva activa",
                f"El vehículo {patente} tiene una reserva activa (hasta {reserva_activa[3]}).\n"
                "Completa o cancela esa reserva antes de cambiarlo a Disponible o En mantención.",
            )
            return

        self.db.update_vehicle_status(vehiculo_id, nuevo_estado)
        self.refresh_vehicles()
        messagebox.showinfo("Estado actualizado", f"El vehículo {patente} ahora está '{nuevo_estado}'.")


if __name__ == "__main__":
    root = tk.Tk()
    app = CarReservationApp(root)
    try:
        root.mainloop()
    except KeyboardInterrupt:
        pass
    finally:
        try:
            root.destroy()
        except tk.TclError:
            pass