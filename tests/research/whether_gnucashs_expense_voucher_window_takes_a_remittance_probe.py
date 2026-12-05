"""Probe: whether GnuCash's own expense voucher window takes a remittance's two lines (Q-060).

This tool stores a remittance as two lines of an expense voucher: +3,000.00 on
Expenses:Salaries and -3,000.00 on Liabilities:Payroll Remittances. Can a
person enter the same two lines in GnuCash's window: is a liability account
offered for a line, and is a negative price kept?

Drives GnuCash's own entry ledger, the register inside the expense voucher
window: gnc_entry_ledger_new with GNCENTRY_EXPVOUCHER_ENTRY on E01's voucher,
then, for each line, the cursor moved onto the blank entry, the cells a person
fills in (date, description, account, quantity, price) each marked changed,
and gnc_entry_ledger_commit_entry, which is what leaving the row runs. The
lines are one employee's month of the author's Canadian case: 5,000.00 net
pay on Expenses:Salaries, and the 3,000.00 owed to the CRA as +3,000.00 on
Expenses:Salaries and -3,000.00 on Liabilities:Payroll Remittances.

Prints:
1. the accounts the window's account column offers, from the list the ledger
   loads into it (`Expense Business entry quickfill`);
2. what each commit returned, and each line the voucher then holds;
3. the voucher posted to Liabilities:Salaries Payable, and its posting splits.

Run inside an image:
  docker run --rm -e TAG=<tag> -v "$PWD:/workspace" -w /workspace \
      gnucash-dev:<tag> sh tests/research/run_a_gui_probe_under_xvfb.sh \
      tests/research/whether_gnucashs_expense_voucher_window_takes_a_remittance_probe.py
"""

import faulthandler
import os
import sys
import tempfile
from ctypes import (
    CDLL,
    RTLD_GLOBAL,
    Structure,
    byref,
    c_char_p,
    c_int,
    c_int64,
    c_void_p,
    create_string_buffer,
)
from datetime import datetime

faulthandler.dump_traceback_later(150, exit=True)

import gnucash  # noqa: E402
from gnucash import Account, Session  # noqa: E402
from gnucash.gnucash_business import Bill, Employee  # noqa: E402
from gnucash.gnucash_core_c import (  # noqa: E402
    ACCT_TYPE_EXPENSE,
    ACCT_TYPE_LIABILITY,
    ACCT_TYPE_PAYABLE,
)

ROOTS = (
    '/usr/lib/x86_64-linux-gnu/gnucash/gnucash',
    '/usr/lib/x86_64-linux-gnu/gnucash',
    '/usr/lib64/gnucash',
    '/usr/lib64',
    '/usr/lib/gnucash',
    '/usr/lib',
)


def load(*names):
    for name in names:
        for root in ROOTS:
            path = os.path.join(root, name)
            if os.path.exists(path):
                return CDLL(path, mode=RTLD_GLOBAL)
    raise SystemExit(f'no library among {names}')


load('libgnc-core-utils.so')
load('libgnc-engine.so', 'libgncmod-engine.so')
load('libgnc-app-utils.so', 'libgncmod-app-utils.so')
CDLL('libgtk-3.so.0', mode=RTLD_GLOBAL)
load('libgnc-gnome-utils.so', 'libgncmod-gnome-utils.so')
load('libgnc-register-core.so', 'libgncmod-register-core.so')
load('libgnc-register-gnome.so', 'libgncmod-register-gnome.so')
load('libgnc-gnome.so')
load('libgnc-ledger-core.so', 'libgncmod-ledger-core.so')
lib = CDLL(None)
# A price or quantity cell can reach gnc_exp_parser_parse, which needs Guile
# started in this process.
if getattr(lib, 'scm_init_guile', None) is not None:
    lib.scm_init_guile()

GNCENTRY_EXPVOUCHER_ENTRY = 10
EXPENSE_QUICKFILL = b'Expense Business entry quickfill'


class Numeric(Structure):
    _fields_ = [('num', c_int64), ('denom', c_int64)]


class VirtualCellLocation(Structure):
    _fields_ = [('virt_row', c_int), ('virt_col', c_int)]


class VirtualLocation(Structure):
    _fields_ = [('vcell_loc', VirtualCellLocation), ('phys_row_offset', c_int),
                ('phys_col_offset', c_int)]


def fn(name, restype, *argtypes):
    f = getattr(lib, name)
    f.restype = restype
    f.argtypes = list(argtypes)
    return f


gtk_init_check = fn('gtk_init_check', c_int, c_void_p, c_void_p)
gnc_set_current_session = fn('gnc_set_current_session', None, c_void_p)
gnc_component_manager_init = fn('gnc_component_manager_init', None)
gnc_entry_ledger_new = fn('gnc_entry_ledger_new', c_void_p, c_void_p, c_int)
gnc_entry_ledger_set_default_invoice = fn('gnc_entry_ledger_set_default_invoice', None,
                                          c_void_p, c_void_p)
gnc_entry_ledger_load_xfer_cells = fn('gnc_entry_ledger_load_xfer_cells', None, c_void_p)
gnc_entry_ledger_get_table = fn('gnc_entry_ledger_get_table', c_void_p, c_void_p)
gnc_entry_ledger_get_blank_entry = fn('gnc_entry_ledger_get_blank_entry', c_void_p, c_void_p)
gnc_entry_ledger_get_entry_virt_loc = fn('gnc_entry_ledger_get_entry_virt_loc', c_int,
                                         c_void_p, c_void_p, c_void_p)
gnc_entry_ledger_commit_entry = fn('gnc_entry_ledger_commit_entry', c_int, c_void_p)
gnc_table_move_cursor = fn('gnc_table_move_cursor', None, c_void_p, VirtualLocation)
gnc_table_layout_get_cell = fn('gnc_table_layout_get_cell', c_void_p, c_void_p, c_char_p)
gnc_basic_cell_set_value = fn('gnc_basic_cell_set_value', None, c_void_p, c_char_p)
gnc_basic_cell_set_changed = fn('gnc_basic_cell_set_changed', None, c_void_p, c_int)
gnc_basic_cell_get_value = fn('gnc_basic_cell_get_value', c_char_p, c_void_p)
gnc_date_cell_set_value = fn('gnc_date_cell_set_value', None, c_void_p, c_int, c_int, c_int)
gnc_price_cell_set_value = fn('gnc_price_cell_set_value', c_int, c_void_p, Numeric)
gnc_combo_cell_set_value = fn('gnc_combo_cell_set_value', None, c_void_p, c_char_p)
gnc_get_shared_account_name_list_store = fn('gnc_get_shared_account_name_list_store',
                                            c_void_p, c_void_p, c_char_p, c_void_p, c_void_p)
gtk_tree_model_get_iter_first = fn('gtk_tree_model_get_iter_first', c_int, c_void_p, c_void_p)
gtk_tree_model_iter_next = fn('gtk_tree_model_iter_next', c_int, c_void_p, c_void_p)
# Variadic: the fixed parameters declared, the column, the out pointer and the
# -1 passed as extra arguments (CLAUDE.md finding 31).
gtk_tree_model_get = fn('gtk_tree_model_get', None, c_void_p, c_void_p)


def ptr(obj):
    inst = getattr(obj, 'instance', obj)
    try:
        return int(inst)
    except TypeError:
        return int(inst.instance)


def session(url, mode):
    if hasattr(gnucash, 'SessionOpenMode'):
        return Session(url, getattr(gnucash.SessionOpenMode, mode))
    return Session(url, is_new=True)


def full_name(account):
    names = []
    while account is not None and account.get_parent() is not None:
        names.append(account.GetName())
        account = account.get_parent()
    return ':'.join(reversed(names))


def figure(numeric):
    return f'{numeric.num() / numeric.denom():.2f}'


print(f'TAG={os.environ.get("TAG")}')
print(f'gtk_init_check -> {gtk_init_check(None, None)}')
sys.stdout.flush()

tmp = tempfile.mkdtemp()
sess = session('xml://' + os.path.join(tmp, 'book.gnucash'), 'SESSION_NEW_STORE')
book = sess.book
cad = book.get_table().lookup('CURRENCY', 'CAD')
root = book.get_root_account()


def account(name, kind, parent):
    acct = Account(book)
    acct.BeginEdit()
    acct.SetName(name)
    acct.SetType(kind)
    acct.SetCommodity(cad)
    parent.append_child(acct)
    acct.CommitEdit()
    return acct


liabilities = account('Liabilities', ACCT_TYPE_LIABILITY, root)
remittances = account('Payroll Remittances', ACCT_TYPE_LIABILITY, liabilities)
payable = account('Salaries Payable', ACCT_TYPE_PAYABLE, liabilities)
expenses = account('Expenses', ACCT_TYPE_EXPENSE, root)
salaries = account('Salaries', ACCT_TYPE_EXPENSE, expenses)
employee = Employee(book, 'E01', cad, 'Employee E01')
# A `Bill`, as GnuCash's Employee → New Expense Voucher makes one: its lines
# are priced on the bill side (CLAUDE.md finding 8).
voucher = Bill(book, 'EXP-2026-11-E01', cad, employee)
voucher.SetDateOpened(datetime(2026, 11, 30))
sess.save()
gnc_set_current_session(ptr(sess))
gnc_component_manager_init()

# The cell factory is empty until the register's cell types are added, which
# the gnucash program does at start-up.
if getattr(lib, 'gnucash_register_add_cell_types', None) is not None:
    lib.gnucash_register_add_cell_types()
elif getattr(lib, 'libgncmod_register_gnome_gnc_module_init', None) is not None:
    lib.libgncmod_register_gnome_gnc_module_init.argtypes = [c_int]
    lib.libgncmod_register_gnome_gnc_module_init(0)

ledger = gnc_entry_ledger_new(ptr(book), GNCENTRY_EXPVOUCHER_ENTRY)
gnc_entry_ledger_set_default_invoice(ledger, ptr(voucher))
gnc_entry_ledger_load_xfer_cells(ledger)
table = gnc_entry_ledger_get_table(ledger)
layout = c_void_p.from_address(table).value            # struct table { TableLayout *layout; ...

# 1. What the account column offers. The ledger has loaded its list under this
# key, so the call hands back that list and its filter is the ledger's own.
store = gnc_get_shared_account_name_list_store(ptr(root), EXPENSE_QUICKFILL, None, None)
offered = []
it = create_string_buffer(64)
more = gtk_tree_model_get_iter_first(store, it)
while more:
    out = c_char_p()
    gtk_tree_model_get(store, it, c_int(0), byref(out), c_int(-1))
    offered.append(out.value.decode() if out.value else None)
    more = gtk_tree_model_iter_next(store, it)
print(f'1. the account column offers: {offered}')
sys.stdout.flush()


def offered_as(path):
    """The account as the window writes it: joined by the book's separator, a dot in these images."""
    return next(name for name in offered
                if name is not None and name.replace('.', ':') == path)


def cell(name):
    found = gnc_table_layout_get_cell(layout, name)
    if not found:
        print(f'  no "{name.decode()}" cell in this ledger')
    return found


def enter_a_line(description, account_name, cents):
    blank = gnc_entry_ledger_get_blank_entry(ledger)
    vcell = VirtualCellLocation()
    gnc_entry_ledger_get_entry_virt_loc(ledger, blank, byref(vcell))
    gnc_table_move_cursor(table, VirtualLocation(vcell, 0, 0))
    date_cell = cell(b'date')
    gnc_date_cell_set_value(date_cell, 30, 11, 2026)
    gnc_basic_cell_set_changed(date_cell, 1)
    text = cell(b'description')
    gnc_basic_cell_set_value(text, description.encode())
    gnc_basic_cell_set_changed(text, 1)
    account_cell = cell(b'bill-account')
    gnc_combo_cell_set_value(account_cell, account_name.encode())
    gnc_basic_cell_set_changed(account_cell, 1)
    quantity = cell(b'quantity')
    gnc_price_cell_set_value(quantity, Numeric(1, 1))
    gnc_basic_cell_set_changed(quantity, 1)
    price = cell(b'price')
    gnc_price_cell_set_value(price, Numeric(cents, 100))
    gnc_basic_cell_set_changed(price, 1)
    shown = {name: gnc_basic_cell_get_value(cell(name.encode()))
             for name in ('bill-account', 'price')}
    committed = gnc_entry_ledger_commit_entry(ledger)
    print(f'  {description!r} on {account_name} at {cents / 100:.2f}: cells hold '
          f'{shown}, gnc_entry_ledger_commit_entry -> {committed}')
    sys.stdout.flush()


print('2. the lines entered:')
enter_a_line('2026-11 salary, net pay', offered_as('Expenses:Salaries'), 500000)
enter_a_line('CRA remittance', offered_as('Expenses:Salaries'), 300000)
enter_a_line('CRA remittance', offered_as('Liabilities:Payroll Remittances'), -300000)

print('  the voucher holds:')
for line in voucher.GetEntries():
    print(f'    {line.GetDescription()!r} {full_name(line.GetBillAccount())} '
          f'quantity {figure(line.GetQuantity())} price {figure(line.GetBillPrice())}')

print('3. posted to Liabilities:Salaries Payable:')
voucher.PostToAccount(payable, datetime(2026, 11, 30), datetime(2026, 11, 30),
                      'November salary: E01', True, False)
for split in voucher.GetPostedTxn().GetSplitList():
    print(f'    {full_name(split.GetAccount())} {figure(split.GetValue())}')
print(f'  voucher total {figure(voucher.GetTotal())}')
sys.stdout.flush()
os._exit(0)
