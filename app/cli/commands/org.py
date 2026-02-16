"""
Organization management commands for CLI.
"""
import typer
import asyncio
from typing import Optional
from rich.console import Console
from rich.table import Table
from sqlmodel import select

from app.cli.utils import get_cli_session, get_or_create_system_admin
from app.services import admin_service
from app.schemas.organization import OrganizationCreate
from app.models.organization import Organization
from app.exceptions import ConflictError, ValidationError, NotFoundError


# Create Typer app for organization commands
app = typer.Typer(help="Manage organizations")
console = Console()


@app.command("create")
def create_organization(
    name: str = typer.Argument(..., help="Organization name"),
    description: Optional[str] = typer.Option(None, "--description", "-d", help="Organization description"),
):
    """
    Create a new organization.
    
    Example:
        admin org create "Tech Club" --description "Technology and innovation club"
    """
    async def _create():
        async for session in get_cli_session():
            try:
                # Get system admin ID
                system_admin_id = await get_or_create_system_admin(session)
                
                # Create organization
                org_data = OrganizationCreate(
                    name=name,
                    description=description
                )
                org = await admin_service.create_organization(
                    session=session,
                    org_data=org_data,
                    admin_id=system_admin_id
                )
                
                console.print(f"✅ [green]Created organization:[/green] {org.name} [dim](ID: {org.id})[/dim]")
                if org.description:
                    console.print(f"   [dim]{org.description}[/dim]")
                    
            except ConflictError as e:
                console.print(f"❌ [red]Error:[/red] {str(e)}")
                raise typer.Exit(code=1)
            except Exception as e:
                console.print(f"❌ [red]Unexpected error:[/red] {str(e)}")
                raise typer.Exit(code=1)
    
    asyncio.run(_create())


@app.command("list")
def list_organizations(
    active_only: bool = typer.Option(True, "--active-only/--all", help="Show only active organizations"),
):
    """
    List all organizations.
    
    Example:
        admin org list
        admin org list --all  # Include inactive
    """
    async def _list():
        async for session in get_cli_session():
            try:
                # Build query
                statement = select(Organization)
                if active_only:
                    statement = statement.where(Organization.is_active == True)
                
                statement = statement.order_by(Organization.name)
                
                result = await session.exec(statement)
                orgs = result.all()
                
                if not orgs:
                    console.print("[yellow]No organizations found.[/yellow]")
                    return
                
                # Create table
                table = Table(title=f"Organizations ({len(orgs)} total)")
                table.add_column("ID", style="cyan", justify="right")
                table.add_column("Name", style="magenta")
                table.add_column("Description", style="white")
                table.add_column("Status", justify="center")
                
                for org in orgs:
                    status = "✅ Active" if org.is_active else "❌ Inactive"
                    table.add_row(
                        str(org.id),
                        org.name,
                        org.description or "[dim]No description[/dim]",
                        status
                    )
                
                console.print(table)
                
            except Exception as e:
                console.print(f"❌ [red]Error:[/red] {str(e)}")
                raise typer.Exit(code=1)
    
    asyncio.run(_list())


@app.command("show")
def show_organization(
    org_id: int = typer.Argument(..., help="Organization ID"),
):
    """
    Show detailed information about an organization.
    
    Example:
        admin org show 1
    """
    async def _show():
        async for session in get_cli_session():
            try:
                # Get organization
                statement = select(Organization).where(Organization.id == org_id)
                result = await session.exec(statement)
                org = result.first()
                
                if not org:
                    console.print(f"❌ [red]Organization with ID {org_id} not found.[/red]")
                    raise typer.Exit(code=1)
                
                # Display details
                console.print(f"\n[bold]Organization Details[/bold]")
                console.print(f"  ID: [cyan]{org.id}[/cyan]")
                console.print(f"  Name: [magenta]{org.name}[/magenta]")
                console.print(f"  Description: {org.description or '[dim]No description[/dim]'}")
                console.print(f"  Status: {'✅ Active' if org.is_active else '❌ Inactive'}")
                console.print(f"  Created: {org.created_at.strftime('%Y-%m-%d %H:%M')}")
                console.print()
                
                # Try to get president info
                try:
                    president_info = await admin_service.get_president_with_details(session, org.id)
                    console.print(f"  President: [green]{president_info.name}[/green] ({president_info.email})")
                    console.print(f"  Student ID: {president_info.student_id}")
                except NotFoundError:
                    console.print(f"  President: [yellow]No president assigned[/yellow]")
                
            except Exception as e:
                console.print(f"❌ [red]Error:[/red] {str(e)}")
                raise typer.Exit(code=1)
    
    asyncio.run(_show())


@app.command("update")
def update_organization(
    org_id: int = typer.Argument(..., help="Organization ID"),
    name: Optional[str] = typer.Option(None, "--name", "-n", help="New name"),
    description: Optional[str] = typer.Option(None, "--description", "-d", help="New description"),
):
    """
    Update an organization's details.
    
    Example:
        admin org update 1 --name "New Name"
        admin org update 1 --description "New description"
    """
    async def _update():
        async for session in get_cli_session():
            try:
                # Get organization
                statement = select(Organization).where(Organization.id == org_id)
                result = await session.exec(statement)
                org = result.first()
                
                if not org:
                    console.print(f"❌ [red]Organization with ID {org_id} not found.[/red]")
                    raise typer.Exit(code=1)
                
                # Check if anything to update
                if not name and description is None:
                    console.print("[yellow]Nothing to update. Provide --name or --description.[/yellow]")
                    return
                
                # Update fields
                if name:
                    org.name = name
                if description is not None:
                    org.description = description
                
                session.add(org)
                await session.commit()
                await session.refresh(org)
                
                console.print(f"✅ [green]Updated organization:[/green] {org.name}")
                
            except Exception as e:
                console.print(f"❌ [red]Error:[/red] {str(e)}")
                raise typer.Exit(code=1)
    
    asyncio.run(_update())


@app.command("deactivate")
def deactivate_organization(
    org_id: int = typer.Argument(..., help="Organization ID"),
):
    """
    Deactivate an organization.
    
    Example:
        admin org deactivate 1
    """
    async def _deactivate():
        async for session in get_cli_session():
            try:
                # Get organization
                statement = select(Organization).where(Organization.id == org_id)
                result = await session.exec(statement)
                org = result.first()
                
                if not org:
                    console.print(f"❌ [red]Organization with ID {org_id} not found.[/red]")
                    raise typer.Exit(code=1)
                
                if not org.is_active:
                    console.print(f"[yellow]Organization '{org.name}' is already inactive.[/yellow]")
                    return
                
                org.is_active = False
                session.add(org)
                await session.commit()
                
                console.print(f"✅ [green]Deactivated organization:[/green] {org.name}")
                
            except Exception as e:
                console.print(f"❌ [red]Error:[/red] {str(e)}")
                raise typer.Exit(code=1)
    
    asyncio.run(_deactivate())


@app.command("activate")
def activate_organization(
    org_id: int = typer.Argument(..., help="Organization ID"),
):
    """
    Activate an organization.
    
    Example:
        admin org activate 1
    """
    async def _activate():
        async for session in get_cli_session():
            try:
                # Get organization
                statement = select(Organization).where(Organization.id == org_id)
                result = await session.exec(statement)
                org = result.first()
                
                if not org:
                    console.print(f"❌ [red]Organization with ID {org_id} not found.[/red]")
                    raise typer.Exit(code=1)
                
                if org.is_active:
                    console.print(f"[yellow]Organization '{org.name}' is already active.[/yellow]")
                    return
                
                org.is_active = True
                session.add(org)
                await session.commit()
                
                console.print(f"✅ [green]Activated organization:[/green] {org.name}")
                
            except Exception as e:
                console.print(f"❌ [red]Error:[/red] {str(e)}")
                raise typer.Exit(code=1)
    
    asyncio.run(_activate())
