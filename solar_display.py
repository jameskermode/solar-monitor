#!/usr/bin/env python3
"""
Solar display updater - runs every 5 minutes
Updates e-ink display with current solar status
"""

import matplotlib
matplotlib.use('Agg')
import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
from datetime import datetime
import sys


from solar_common import (
    FoxESSClient, 
    display_on_eink,
    setup_eink_style,
    save_figure_preview,
    WIDTH, 
    HEIGHT
)
from config import CONFIG


def create_main_display(real_time_data, daily_stats):
    """Create main solar monitoring display - LANDSCAPE orientation"""
    
    setup_eink_style()
    fig = plt.figure(figsize=(WIDTH/100, HEIGHT/100), dpi=100, facecolor='white')
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, 26.4)  # Scaled for landscape width
    ax.set_ylim(0, 17.6)  # Scaled for landscape height
    ax.axis('off')
    
    # Extract data
    generation = real_time_data.get('generationPower', 0) / 1000
    consumption = real_time_data.get('loadsPower', 0) / 1000
    grid_import = real_time_data.get('gridConsumptionPower', 0) / 1000
    grid_export = real_time_data.get('feedinPower', 0) / 1000
    battery_soc = real_time_data.get('SoC', 0)
    
    daily_generation = daily_stats.get('generation', 0)
    daily_feedin = daily_stats.get('feedin', 0)
    daily_consumption = daily_stats.get('loads', 0)
    daily_grid_import = daily_stats.get('gridConsumption', 0)
    
    net_grid = grid_export - grid_import
    
    # ===== TITLE =====
    current_time = datetime.now().strftime('%H:%M')
    ax.text(13.2, 16.5, f'Solar Monitor - {current_time}', 
            ha='center', va='top', fontsize=10, weight='bold')
    
    # ===== LEFT SIDE: CURRENT POWER =====
    x_left = 0.5
    y_pos = 15
    
    ax.text(6.5, y_pos, 'CURRENT POWER', ha='center', va='top', 
            fontsize=8, weight='bold')
    
    # Solar Generation
    y_pos -= 1.5
    ax.add_patch(Rectangle((x_left, y_pos-0.7), 6, 0.9, 
                           facecolor='lightgray', edgecolor='black', linewidth=1))
    ax.text(x_left + 0.3, y_pos-0.35, '☀ Solar:', ha='left', va='center', fontsize=7)
    ax.text(x_left + 5.5, y_pos-0.35, f'{generation:.2f} kW', 
            ha='right', va='center', fontsize=9, weight='bold')
    
    # Home Consumption
    y_pos -= 1.2
    ax.add_patch(Rectangle((x_left, y_pos-0.7), 6, 0.9, 
                           facecolor='lightgray', edgecolor='black', linewidth=1))
    ax.text(x_left + 0.3, y_pos-0.35, '  Home:', ha='left', va='center', fontsize=7)
    ax.text(x_left + 5.5, y_pos-0.35, f'{consumption:.2f} kW', 
            ha='right', va='center', fontsize=9, weight='bold')
    
    # Grid Import/Export
    y_pos -= 1.2
    if net_grid > 0.01:
        color = 'lightgreen'
        symbol = '⬆'
        label = 'Export:'
        value = net_grid
    elif net_grid < -0.01:
        color = 'lightcoral'
        symbol = '⬇'
        label = 'Import:'
        value = abs(net_grid)
    else:
        color = 'lightgray'
        symbol = '−'
        label = 'Grid:'
        value = 0
    
    ax.add_patch(Rectangle((x_left, y_pos-0.7), 6, 0.9, 
                           facecolor=color, edgecolor='black', linewidth=1))
    ax.text(x_left + 0.3, y_pos-0.35, f'{symbol} {label}', ha='left', va='center', fontsize=7)
    ax.text(x_left + 5.5, y_pos-0.35, f'{value:.2f} kW', 
            ha='right', va='center', fontsize=9, weight='bold')
    
    # ===== BATTERY (CENTER) =====
    y_pos -= 2.0
    ax.text(6.5, y_pos, 'BATTERY', ha='center', va='top', 
            fontsize=8, weight='bold')
    
    y_pos -= 1.0
    battery_width = 11
    battery_height = 0.8
    battery_x = 1.2
    
    ax.add_patch(Rectangle((battery_x, y_pos-battery_height), 
                           battery_width, battery_height,
                           facecolor='white', edgecolor='black', linewidth=2))
    
    fill_width = battery_width * (battery_soc / 100)
    if battery_soc > 60:
        fill_color = 'green'
    elif battery_soc > 30:
        fill_color = 'orange'
    else:
        fill_color = 'red'
    
    ax.add_patch(Rectangle((battery_x, y_pos-battery_height), 
                           fill_width, battery_height,
                           facecolor=fill_color, edgecolor='none'))
    
    ax.text(battery_x + battery_width/2, y_pos-battery_height/2, f'{battery_soc:.0f}%', 
            ha='center', va='center', fontsize=10, weight='bold', color='white',
            bbox=dict(boxstyle='round,pad=0.3', facecolor='black', alpha=0.7))
    
    # ===== RIGHT SIDE: TODAY'S TOTALS =====
    x_right = 13.5
    y_pos = 15
    
    ax.text(x_right + 6, y_pos, 'TODAY\'S TOTALS', ha='center', va='top', 
            fontsize=8, weight='bold')
    
    y_pos -= 1.5
    ax.text(x_right, y_pos, '☀ Generated:', ha='left', va='center', fontsize=7)
    ax.text(x_right + 11.5, y_pos, f'{daily_generation:.1f} kWh', 
            ha='right', va='center', fontsize=8, weight='bold')
    
    y_pos -= 1.0
    ax.text(x_right, y_pos, '🏠 Consumed:', ha='left', va='center', fontsize=7)
    ax.text(x_right + 11.5, y_pos, f'{daily_consumption:.1f} kWh', 
            ha='right', va='center', fontsize=8, weight='bold')
    
    y_pos -= 1.0
    ax.text(x_right, y_pos, '⬆ Exported:', ha='left', va='center', fontsize=7)
    ax.text(x_right + 11.5, y_pos, f'{daily_feedin:.1f} kWh', 
            ha='right', va='center', fontsize=8, weight='bold')
    
    y_pos -= 1.0
    ax.text(x_right, y_pos, '⬇ Imported:', ha='left', va='center', fontsize=7)
    ax.text(x_right + 11.5, y_pos, f'{daily_grid_import:.1f} kWh', 
            ha='right', va='center', fontsize=8, weight='bold')
    
    # Self-sufficiency
    if daily_consumption > 0:
        self_sufficient = ((daily_consumption - daily_grid_import) / daily_consumption) * 100
        y_pos -= 1.3
        ax.text(x_right + 6, y_pos, f'Self-sufficiency: {self_sufficient:.0f}%', 
                ha='center', va='center', fontsize=7, style='italic')
    
    # Footer
    ax.text(13.2, 0.5, datetime.now().strftime('%a %d %b %Y'), 
            ha='center', va='bottom', fontsize=6, style='italic', color='gray')
    
    return fig

def main(force_full_refresh=False):
    """Main display update"""
    
    timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    print(f"[{timestamp}] Updating display...")
    
    # Fetch data
    fox_client = FoxESSClient(CONFIG.fox_api_key)
    
    real_time = fox_client.get_real_time_data(CONFIG.device_sn)
    if not real_time:
        print("Failed to fetch real-time data")
        return False
    
    daily_stats = fox_client.get_power_stats(CONFIG.device_sn)
    if not daily_stats:
        print("Failed to fetch daily statistics")
        return False
    
    # Create display
    fig = create_main_display(real_time, daily_stats)
    save_figure_preview(fig, 'tmp.png')
    
    # Update e-ink
    use_partial = not force_full_refresh
    display_on_eink(fig, use_partial=use_partial)
    
    print("Display updated successfully")
    return True


if __name__ == "__main__":
    # Check for force refresh flag
    force_refresh = '--full-refresh' in sys.argv
    
    try:
        main(force_full_refresh=force_refresh)
    except Exception as e:
        print(f"Error: {e}")
        import traceback
        traceback.print_exc()
        sys.exit(1)
