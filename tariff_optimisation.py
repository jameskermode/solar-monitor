#!/usr/bin/env python3
"""
Tariff optimizer - runs once daily at 8pm
Analyzes tomorrow's forecast and configures battery charging
"""

import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
from datetime import datetime, timedelta
import numpy as np

from solar_common import (
    FoxESSClient,
    SolarForecastClient,
    OptimizationFeedback,
    save_figure_preview,
    WIDTH,
    HEIGHT
)
from config import CONFIG


class TariffOptimizer:
    """Optimize battery charging/discharging for time-of-use tariffs"""
    
    def __init__(self, config):
        self.config = config
    
    def calculate_optimal_strategy(self, current_soc, tomorrow_solar_kwh, 
                                   typical_daily_consumption_kwh):
        """Calculate optimal battery strategy for tomorrow"""
        
        hourly_pattern = self._estimate_hourly_consumption(typical_daily_consumption_kwh)
        hourly_solar = self._estimate_hourly_solar(tomorrow_solar_kwh)
        
        current_battery_kwh = (current_soc / 100) * self.config.battery_capacity_kwh
        
        # Simulate both strategies
        strategy_no_charge = self._simulate_day(
            current_battery_kwh, hourly_solar, hourly_pattern, 
            charge_from_grid=False
        )
        
        strategy_offpeak_charge = self._simulate_day(
            current_battery_kwh, hourly_solar, hourly_pattern,
            charge_from_grid=True
        )
        
        # Calculate savings
        savings = strategy_no_charge['total_cost'] - strategy_offpeak_charge['total_cost']
        
        # Build recommendation
        recommendation = {
            'charge_tonight': savings > 0.50,
            'charge_amount_kwh': 0,
            'charge_to_soc': 0,
            'expected_savings': abs(savings),
            'no_charge_cost': strategy_no_charge['total_cost'],
            'with_charge_cost': strategy_offpeak_charge['total_cost'],
            'peak_coverage': strategy_offpeak_charge['peak_battery_coverage'],
        }
        
        if recommendation['charge_tonight']:
            # Calculate optimal charge amount
            peak_consumption = sum(hourly_pattern[self.config.peak_start:self.config.peak_end])
            peak_solar = sum(hourly_solar[self.config.peak_start:self.config.peak_end])
            peak_deficit = max(0, peak_consumption - peak_solar)
            
            evening_consumption = sum(hourly_pattern[self.config.peak_end:23])
            
            target_battery = min(
                self.config.battery_capacity_kwh,
                current_battery_kwh + peak_deficit + (evening_consumption * 0.5)
            )
            
            recommendation['charge_amount_kwh'] = max(0, target_battery - current_battery_kwh)
            recommendation['charge_to_soc'] = (target_battery / self.config.battery_capacity_kwh) * 100
            
            charge_hours = self.config.super_offpeak_end - self.config.super_offpeak_start
            recommendation['charge_power_kw'] = recommendation['charge_amount_kwh'] / charge_hours
            recommendation['charge_duration_hours'] = charge_hours
        
        return recommendation
    
    def _estimate_hourly_consumption(self, daily_total_kwh):
        """Estimate hourly consumption pattern"""
        pattern = np.array([
            0.3, 0.2, 0.2, 0.2, 0.3, 0.4,  # 00-05
            0.6, 0.8, 1.0, 0.7, 0.5, 0.5,  # 06-11
            0.5, 0.5, 0.6, 0.7, 1.2, 1.5,  # 12-17
            1.8, 1.5, 1.2, 0.9, 0.7, 0.5   # 18-23
        ])
        return pattern * (daily_total_kwh / pattern.sum())
    
    def _estimate_hourly_solar(self, daily_total_kwh):
        """Estimate hourly solar generation"""
        solar_pattern = np.zeros(24)
        for h in range(6, 21):
            solar_pattern[h] = np.exp(-((h - 13) ** 2) / 18)
        
        if solar_pattern.sum() > 0:
            return solar_pattern * (daily_total_kwh / solar_pattern.sum())
        return solar_pattern
    
    def _simulate_day(self, starting_battery_kwh, hourly_solar, 
                     hourly_consumption, charge_from_grid=False):
        """Simulate a day with given battery strategy"""
        
        battery_kwh = starting_battery_kwh
        total_cost = 0
        peak_battery_used = 0
        
        # Charge from grid during super off-peak
        if charge_from_grid:
            charge_amount = min(
                self.config.battery_capacity_kwh - battery_kwh,
                self.config.battery_capacity_kwh * 0.8
            )
            total_cost += charge_amount * self.config.super_offpeak_rate
            battery_kwh += charge_amount
        
        # Simulate each hour
        for hour in range(24):
            solar = hourly_solar[hour]
            consumption = hourly_consumption[hour]
            net_solar = solar - consumption
            
            if net_solar > 0:
                # Excess solar - charge battery or export
                can_charge = self.config.battery_capacity_kwh - battery_kwh
                battery_charge = min(can_charge, net_solar)
                battery_kwh += battery_charge
                
                export = net_solar - battery_charge
                if export > 0:
                    total_cost -= export * self.config.export_rate
            else:
                # Deficit - use battery or import
                deficit = abs(net_solar)
                
                is_peak = self.config.peak_start <= hour < self.config.peak_end
                
                if is_peak or battery_kwh > self.config.battery_capacity_kwh * 0.3:
                    battery_discharge = min(battery_kwh, deficit)
                    battery_kwh -= battery_discharge
                    deficit -= battery_discharge
                    
                    if is_peak:
                        peak_battery_used += battery_discharge
                
                if deficit > 0:
                    rate = self._get_rate_for_hour(hour)
                    total_cost += deficit * rate
        
        # Calculate peak coverage
        peak_consumption = sum(hourly_consumption[self.config.peak_start:self.config.peak_end])
        peak_coverage = (peak_battery_used / peak_consumption * 100) if peak_consumption > 0 else 0
        
        return {
            'total_cost': total_cost,
            'peak_battery_coverage': peak_coverage
        }
    
    def _get_rate_for_hour(self, hour):
        """Get import rate for given hour"""
        if self.config.super_offpeak_start <= hour < self.config.super_offpeak_end:
            return self.config.super_offpeak_rate
        elif self.config.peak_start <= hour < self.config.peak_end:
            return self.config.peak_rate
        else:
            return self.config.standard_rate


def create_optimizer_display(current_soc, tomorrow_forecast, 
                             daily_consumption, recommendation):
    """Create tariff optimization display - LANDSCAPE orientation"""
    
    fig = plt.figure(figsize=(WIDTH/100, HEIGHT/100), dpi=100, facecolor='white')
    ax = fig.add_axes([0, 0, 1, 1])
    ax.set_xlim(0, 26.4)
    ax.set_ylim(0, 17.6)
    ax.axis('off')
    
    # ===== TITLE =====
    ax.text(13.2, 16.5, '💰 TARIFF OPTIMIZER', ha='center', fontsize=9, weight='bold')
    
    # ===== LEFT SIDE: FORECAST & COST =====
    x_left = 0.5
    y = 15
    
    ax.text(x_left, y, f'Tomorrow: {tomorrow_forecast:.1f} kWh solar', 
            ha='left', fontsize=6)
    ax.text(x_left + 11.5, y, f'Use: {daily_consumption:.1f} kWh', 
            ha='right', fontsize=6)
    
    # Cost comparison
    y -= 1.5
    ax.text(6.5, y, 'COST COMPARISON', ha='center', fontsize=7, weight='bold')
    
    y -= 1.0
    no_charge_cost = recommendation['no_charge_cost']
    ax.add_patch(Rectangle((x_left, y-0.6), 5.5, 0.8, 
                           facecolor='lightgray', edgecolor='black', linewidth=1))
    ax.text(x_left + 0.3, y-0.2, 'No charge:', ha='left', fontsize=6)
    ax.text(x_left + 5.2, y-0.2, f'£{no_charge_cost:.2f}', 
            ha='right', fontsize=7, weight='bold')
    
    with_charge_cost = recommendation['with_charge_cost']
    ax.add_patch(Rectangle((x_left + 6.5, y-0.6), 5.5, 0.8, 
                           facecolor='lightgreen', edgecolor='black', linewidth=1))
    ax.text(x_left + 6.8, y-0.2, 'With charge:', ha='left', fontsize=6)
    ax.text(x_left + 11.7, y-0.2, f'£{with_charge_cost:.2f}', 
            ha='right', fontsize=7, weight='bold')
    
    # Savings
    y -= 1.5
    savings = recommendation['expected_savings']
    if recommendation['charge_tonight']:
        ax.text(6.5, y, f'💷 SAVE £{savings:.2f}', ha='center', 
                fontsize=11, weight='bold', color='green')
    else:
        ax.text(6.5, y, f'Saving only £{savings:.2f}', ha='center', 
                fontsize=8, style='italic', color='gray')
    
    # ===== RIGHT SIDE: RECOMMENDATION =====
    x_right = 13.5
    y = 15
    
    if recommendation['charge_tonight']:
        box_color = 'lightgreen'
        border_color = 'darkgreen'
        symbol = '⚡'
        title = 'CHARGE TONIGHT'
    else:
        box_color = 'lightyellow'
        border_color = 'orange'
        symbol = '✓'
        title = 'NO CHARGE NEEDED'
    
    ax.add_patch(Rectangle((x_right, y-11), 12, 10.5, 
                           facecolor=box_color, edgecolor=border_color, 
                           linewidth=2))
    
    y -= 1.5
    ax.text(x_right + 6, y, f'{symbol} {title}', ha='center', 
            fontsize=8, weight='bold')
    
    if recommendation['charge_tonight']:
        y -= 1.5
        ax.text(x_right + 6, y, f'Charge to {recommendation["charge_to_soc"]:.0f}% SoC', 
                ha='center', fontsize=7)
        
        y -= 1.0
        ax.text(x_right + 6, y, f'({recommendation["charge_amount_kwh"]:.1f} kWh needed)', 
                ha='center', fontsize=6)
        
        y -= 1.2
        ax.text(x_right + 6, y, f'{CONFIG.super_offpeak_start}-{CONFIG.super_offpeak_end}am @ {int(CONFIG.super_offpeak_rate*100)}p/kWh', 
                ha='center', fontsize=6, style='italic')
        
        y -= 1.2
        ax.text(x_right + 6, y, f'Peak coverage: {recommendation["peak_coverage"]:.0f}%', 
                ha='center', fontsize=6, color='darkgreen')
    else:
        y -= 1.5
        ax.text(x_right + 6, y, f'Current {current_soc:.0f}% sufficient', 
                ha='center', fontsize=7)
        
        y -= 1.0
        ax.text(x_right + 6, y, 'Solar will handle peak period', 
                ha='center', fontsize=6, style='italic')
    
    # Tariff reminder
    y -= 2.5
    ax.text(x_right + 6, y, 'TARIFF PERIODS', ha='center', fontsize=6, weight='bold')
    y -= 0.8
    ax.text(x_right + 1, y, f'{CONFIG.super_offpeak_start}-{CONFIG.super_offpeak_end}am:', 
            ha='left', fontsize=5)
    ax.text(x_right + 5, y, f'{int(CONFIG.super_offpeak_rate*100)}p/kWh', 
            ha='left', fontsize=5, weight='bold', color='green')
    ax.text(x_right + 7, y, f'{CONFIG.peak_start-12}-{CONFIG.peak_end-12}pm:', 
            ha='left', fontsize=5)
    ax.text(x_right + 10.5, y, f'{int(CONFIG.peak_rate*100)}p/kWh', 
            ha='left', fontsize=5, weight='bold', color='red')
    
    # Footer
    ax.text(13.2, 0.5, datetime.now().strftime('%a %d %b %Y'), 
            ha='center', va='bottom', fontsize=6, style='italic', color='gray')
    
    return fig


def main():
    """Run tariff optimization"""
    
    timestamp = datetime.now().strftime('%Y-%m-%d %H:%M:%S')
    print(f"\n{'='*60}")
    print(f"TARIFF OPTIMIZATION - {timestamp}")
    print(f"{'='*60}\n")
    
    # Fetch current data
    fox_client = FoxESSClient(CONFIG.fox_api_key)
    
    real_time = fox_client.get_real_time_data(CONFIG.device_sn)
    if not real_time:
        print("Failed to fetch real-time data")
        return False
    
    daily_stats = fox_client.get_power_stats(CONFIG.device_sn)
    if not daily_stats:
        print("Failed to fetch daily statistics")
        return False
    
    # Fetch solar forecast
    forecast_client = SolarForecastClient(
        CONFIG.latitude, CONFIG.longitude, 
        CONFIG.panel_declination, CONFIG.panel_azimuth, 
        CONFIG.system_kwp
    )
    
    tomorrow_forecast = forecast_client.get_tomorrow_forecast()
    if not tomorrow_forecast:
        print("Warning: Could not fetch forecast, using conservative estimate")
        tomorrow_forecast = CONFIG.typical_daily_consumption_kwh * 0.5
    
    print(f"Tomorrow's forecast: {tomorrow_forecast:.1f} kWh")
    
    # Run optimization
    optimizer = TariffOptimizer(CONFIG)
    
    current_soc = real_time.get('SoC', 50)
    daily_consumption = daily_stats.get('loads', CONFIG.typical_daily_consumption_kwh)
    if daily_consumption == 0:
        daily_consumption = CONFIG.typical_daily_consumption_kwh
    
    recommendation = optimizer.calculate_optimal_strategy(
        current_soc,
        tomorrow_forecast,
        daily_consumption
    )
    
    # Print results
    print(f"Current SoC: {current_soc:.0f}%")
    print(f"Daily consumption: {daily_consumption:.1f} kWh")
    print(f"\n{'='*60}")
    print(f"RECOMMENDATION: {'⚡ CHARGE TONIGHT' if recommendation['charge_tonight'] else '✓ NO CHARGE NEEDED'}")
    print(f"{'='*60}")
    
    if recommendation['charge_tonight']:
        print(f"  Charge to: {recommendation['charge_to_soc']:.0f}% SoC")
        print(f"  Amount: {recommendation['charge_amount_kwh']:.1f} kWh")
        print(f"  Power: {recommendation['charge_power_kw']:.1f} kW")
        print(f"  Duration: {recommendation['charge_duration_hours']} hours")
        print(f"  Expected savings: £{recommendation['expected_savings']:.2f}")
        print(f"  Peak coverage: {recommendation['peak_coverage']:.0f}%")
    
    print(f"\nCost comparison:")
    print(f"  Without charging: £{recommendation['no_charge_cost']:.2f}")
    print(f"  With charging: £{recommendation['with_charge_cost']:.2f}")
    
    # Configure inverter
    print(f"\n{'='*60}")
    print("CONFIGURING INVERTER")
    print(f"{'='*60}")
    
    if recommendation['charge_tonight']:
        print("Setting battery to charge from grid...")
        result = fox_client.set_charging_schedule(
            device_sn=CONFIG.device_sn,
            enable=True,
            start_time=f"{CONFIG.super_offpeak_start:02d}:00",
            end_time=f"{CONFIG.super_offpeak_end:02d}:00",
            power_kw=recommendation.get('charge_power_kw', 3.0),
            target_soc=int(recommendation['charge_to_soc'])
        )
        if result and result.get('errno') == 0:
            print("✓ Charging schedule configured successfully")
        else:
            print("✗ Failed to configure charging schedule")
    else:
        print("Disabling grid charging...")
        result = fox_client.set_charging_schedule(
            device_sn=CONFIG.device_sn,
            enable=False
        )
        if result:
            print("✓ Charging disabled successfully")
        else:
            print("✗ Failed to disable charging")
    
    # Save prediction for feedback analysis
    tomorrow = datetime.now() + timedelta(days=1)
    tomorrow_str = tomorrow.strftime('%Y-%m-%d')
    
    feedback = OptimizationFeedback()
    
    prediction_data = {
        'forecast_solar_kwh': tomorrow_forecast,
        'predicted_consumption_kwh': daily_consumption,
        'current_soc': current_soc,
        'charge_decision': recommendation['charge_tonight'],
        'charge_to_soc': recommendation.get('charge_to_soc', current_soc),
        'charge_amount_kwh': recommendation.get('charge_amount_kwh', 0),
        'predicted_cost_with_optimization': recommendation['with_charge_cost'],
        'baseline_cost': recommendation['no_charge_cost'],
        'predicted_savings': recommendation['expected_savings'],
        'peak_coverage_predicted': recommendation['peak_coverage']
    }
    
    feedback.save_prediction(tomorrow_str, prediction_data)
    print(f"\n✓ Prediction saved for feedback analysis")
    
    # Create display
    print("\nCreating optimizer display...")
    fig = create_optimizer_display(
        current_soc,
        tomorrow_forecast,
        daily_consumption,
        recommendation
    )
    
    save_figure_preview(fig, 'tariff_optimizer.png')
    
    print("\nOptimization complete!")
    return True


if __name__ == "__main__":
    try:
        main()
    except Exception as e:
        print(f"Error: {e}")
        import traceback
        traceback.print_exc()
