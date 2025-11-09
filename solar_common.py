"""
Shared code for solar monitoring system
"""

import matplotlib.pyplot as plt
from matplotlib.patches import Rectangle
import requests
from datetime import datetime, timedelta
from waveshare_epd import epd2in7_V2
from PIL import Image, ImageOps
import numpy as np
from dataclasses import dataclass
import json
from pathlib import Path

# Use foxesscloud OpenAPI module
import foxesscloud.openapi as fox_api

# Display constants
WIDTH = 264
HEIGHT = 176

@dataclass
class SolarConfig:
    """System configuration"""
    # FoX ESS API
    fox_api_key: str
    device_sn: str
    
    # Solar forecast
    latitude: float
    longitude: float
    panel_declination: int
    panel_azimuth: int
    system_kwp: float
    
    # Battery
    battery_capacity_kwh: float
    typical_daily_consumption_kwh: float
    
    # Tariff
    super_offpeak_rate: float = 0.09
    standard_rate: float = 0.24
    peak_rate: float = 0.42
    export_rate: float = 0.15
    super_offpeak_start: int = 2
    super_offpeak_end: int = 5
    peak_start: int = 16
    peak_end: int = 19


class FoxESSClient:
    """Client for FoX ESS Cloud API using foxesscloud.openapi module"""
    
    def __init__(self, api_key, device_sn=None, time_zone="Europe/London"):
        # Configure the foxesscloud.openapi module
        fox_api.api_key = api_key
        if device_sn:
            fox_api.device_sn = device_sn
        fox_api.time_zone = time_zone
        
        self.api_key = api_key
        self.device_sn = device_sn
        
    def get_real_time_data(self, device_sn):
        """Get current/real-time data for a device"""
        try:
            # Set the device SN if different
            if device_sn != fox_api.device_sn:
                fox_api.device_sn = device_sn

            vars = ['feedinPower', 'gridConsumptionPower',
                    'loadsPower', 'generationPower',
                    'batChargePower', 'batDischargePower',
                    'SoC']
            results = fox_api.get_real(vars)
            if results:
                # Extract the data we need
                data = {
                    key: value.get('value', 0) for (key, value) in zip(vars, results)
                }
                return data
            return None
                
        except Exception as e:
            print(f"Error getting real-time data: {e}")
            return None
    
    def get_power_stats(self, device_sn):
        """Get daily power statistics"""
        try:
            # Set the device SN if different
            if device_sn != fox_api.device_sn:
                fox_api.device_sn = device_sn

            report_vars = ['generation', 'loads', 'feedin', 'gridConsumption']
            results = fox_api.get_report(v=report_vars)
            if results:
                data = { key: result.get('total') for (key, result) in zip(report_vars, results) }
                return data
            return None
                
        except Exception as e:
            print(f"Error getting power stats: {e}")
            return None
    
    def set_charging_schedule(self, device_sn, enable, start_time="02:00", 
                             end_time="05:00", power_kw=3.0, target_soc=80):
        """Enable/disable grid charging schedule"""
        try:
            # Set the device SN if different
            if device_sn != fox_api.device_sn:
                fox_api.device_sn = device_sn
            
            if enable:
                # Get current settings
                current_settings = fox_api.get_charge()
                
                # Update charge settings
                # Note: The exact parameters depend on your inverter model
                # This is a best-effort implementation
                result = fox_api.set_charge(
                    enable=True,
                    start=start_time,
                    end=end_time,
                    min_soc=target_soc
                )
                
                print(f"✓ Charging enabled: {start_time}-{end_time}, target {target_soc}%")
                return result is not None
                
            else:
                # Disable charging
                result = fox_api.set_charge(enable=False)
                print("✓ Charging disabled")
                return result is not None
            
        except Exception as e:
            print(f"Error setting charging schedule: {e}")
            print(f"  Note: Available methods: {[m for m in dir(fox_api) if not m.startswith('_')]}")
            return False


class SolarForecastClient:
    """Client for forecast.solar API"""
    
    def __init__(self, latitude, longitude, declination, azimuth, kwp):
        self.latitude = latitude
        self.longitude = longitude
        self.declination = declination
        self.azimuth = azimuth
        self.kwp = kwp
        self.base_url = "https://api.forecast.solar"
    
    def get_forecast(self):
        """Get solar production forecast"""
        endpoint = f"{self.base_url}/estimate/{self.latitude}/{self.longitude}/{self.declination}/{self.azimuth}/{self.kwp}"
        
        try:
            response = requests.get(endpoint, timeout=10)
            response.raise_for_status()
            data = response.json()
            return data.get('result', {})
        except requests.exceptions.RequestException as e:
            print(f"Forecast request failed: {e}")
            return None
    
    def get_tomorrow_forecast(self):
        """Get total expected generation for tomorrow"""
        forecast = self.get_forecast()
        
        if not forecast or 'watt_hours_day' not in forecast:
            return None
        
        tomorrow = (datetime.now() + timedelta(days=1)).strftime('%Y-%m-%d')
        watt_hours_day = forecast['watt_hours_day']
        
        if tomorrow in watt_hours_day:
            return watt_hours_day[tomorrow] / 1000  # Convert Wh to kWh
        
        return None


class OptimizationFeedback:
    """Track and analyze optimization performance"""
    
    def __init__(self, data_dir='/home/pi/solar/data'):
        self.data_dir = Path(data_dir)
        self.data_dir.mkdir(parents=True, exist_ok=True)
        self.predictions_file = self.data_dir / 'predictions.jsonl'
        self.actuals_file = self.data_dir / 'actuals.jsonl'
    
    def save_prediction(self, date, prediction_data):
        """Save optimization prediction for future comparison"""
        record = {
            'prediction_date': datetime.now().strftime('%Y-%m-%d'),
            'target_date': date,
            'timestamp': datetime.now().isoformat(),
            **prediction_data
        }
        
        with open(self.predictions_file, 'a') as f:
            f.write(json.dumps(record) + '\n')
    
    def save_actual(self, date, actual_data):
        """Save actual performance data"""
        record = {
            'date': date,
            'timestamp': datetime.now().isoformat(),
            **actual_data
        }
        
        with open(self.actuals_file, 'a') as f:
            f.write(json.dumps(record) + '\n')
    
    def get_prediction_for_date(self, date):
        """Get prediction made for a specific date"""
        if not self.predictions_file.exists():
            return None
        
        with open(self.predictions_file, 'r') as f:
            for line in f:
                record = json.loads(line)
                if record['target_date'] == date:
                    return record
        return None
    
    def get_actual_for_date(self, date):
        """Get actual data for a specific date"""
        if not self.actuals_file.exists():
            return None
        
        with open(self.actuals_file, 'r') as f:
            for line in f:
                record = json.loads(line)
                if record['date'] == date:
                    return record
        return None
    
    def analyze_performance(self, days=30):
        """Analyze optimizer performance over recent history"""
        if not self.predictions_file.exists():
            return None
        
        predictions = []
        with open(self.predictions_file, 'r') as f:
            for line in f:
                predictions.append(json.loads(line))
        
        predictions = sorted(predictions, key=lambda x: x['target_date'], reverse=True)[:days]
        
        matched_data = []
        for pred in predictions:
            actual = self.get_actual_for_date(pred['target_date'])
            if actual:
                matched_data.append({
                    'prediction': pred,
                    'actual': actual
                })
        
        if not matched_data:
            return None
        
        forecast_errors = []
        consumption_errors = []
        cost_prediction_errors = []
        charge_decisions = {'correct': 0, 'incorrect': 0, 'total': 0}
        
        for match in matched_data:
            pred = match['prediction']
            actual = match['actual']
            
            if 'forecast_solar_kwh' in pred and 'actual_solar_kwh' in actual:
                forecast_error = abs(pred['forecast_solar_kwh'] - actual['actual_solar_kwh'])
                forecast_error_pct = (forecast_error / pred['forecast_solar_kwh'] * 100) if pred['forecast_solar_kwh'] > 0 else 0
                forecast_errors.append(forecast_error_pct)
            
            if 'predicted_consumption_kwh' in pred and 'actual_consumption_kwh' in actual:
                consumption_error = abs(pred['predicted_consumption_kwh'] - actual['actual_consumption_kwh'])
                consumption_error_pct = (consumption_error / pred['predicted_consumption_kwh'] * 100) if pred['predicted_consumption_kwh'] > 0 else 0
                consumption_errors.append(consumption_error_pct)
            
            if 'predicted_cost_with_optimization' in pred and 'actual_cost' in actual:
                cost_error = abs(pred['predicted_cost_with_optimization'] - actual['actual_cost'])
                cost_prediction_errors.append(cost_error)
            
            if 'charge_decision' in pred and 'should_have_charged' in actual:
                charge_decisions['total'] += 1
                if pred['charge_decision'] == actual['should_have_charged']:
                    charge_decisions['correct'] += 1
                else:
                    charge_decisions['incorrect'] += 1
        
        analysis = {
            'days_analyzed': len(matched_data),
            'forecast_accuracy': {
                'mean_error_pct': np.mean(forecast_errors) if forecast_errors else None,
                'median_error_pct': np.median(forecast_errors) if forecast_errors else None
            },
            'consumption_accuracy': {
                'mean_error_pct': np.mean(consumption_errors) if consumption_errors else None,
                'median_error_pct': np.median(consumption_errors) if consumption_errors else None
            },
            'cost_prediction_accuracy': {
                'mean_error_gbp': np.mean(cost_prediction_errors) if cost_prediction_errors else None,
                'median_error_gbp': np.median(cost_prediction_errors) if cost_prediction_errors else None
            },
            'charge_decisions': {
                'accuracy_pct': (charge_decisions['correct'] / charge_decisions['total'] * 100) if charge_decisions['total'] > 0 else None,
                'correct': charge_decisions['correct'],
                'incorrect': charge_decisions['incorrect'],
                'total': charge_decisions['total']
            }
        }
        
        return analysis
    
    def calculate_actual_savings(self, date, prediction):
        """Calculate actual savings/cost compared to prediction"""
        actual = self.get_actual_for_date(date)
        if not actual:
            return None
        
        return {
            'date': date,
            'predicted_cost': prediction.get('predicted_cost_with_optimization'),
            'actual_cost': actual.get('actual_cost'),
            'predicted_savings': prediction.get('predicted_savings'),
            'actual_savings': prediction.get('baseline_cost', 0) - actual.get('actual_cost', 0),
            'forecast_accuracy': {
                'predicted_solar': prediction.get('forecast_solar_kwh'),
                'actual_solar': actual.get('actual_solar_kwh'),
                'error_pct': abs(prediction.get('forecast_solar_kwh', 0) - actual.get('actual_solar_kwh', 0)) / prediction.get('forecast_solar_kwh', 1) * 100 if prediction.get('forecast_solar_kwh', 0) > 0 else 0
            },
            'charged': actual.get('charged_from_grid', False),
            'charge_amount_kwh': actual.get('charge_amount_kwh', 0)
        }
    
    def suggest_calibrations(self, analysis):
        """Suggest calibration adjustments based on performance analysis"""
        suggestions = []
        
        if not analysis:
            return suggestions
        
        forecast_error = analysis['forecast_accuracy'].get('mean_error_pct')
        if forecast_error and forecast_error > 20:
            suggestions.append({
                'component': 'solar_forecast',
                'issue': f'Solar forecast error is high ({forecast_error:.1f}%)',
                'suggestion': 'Consider adding a safety margin to forecast or using a different forecast source'
            })
        
        consumption_error = analysis['consumption_accuracy'].get('mean_error_pct')
        if consumption_error and consumption_error > 15:
            suggestions.append({
                'component': 'consumption_model',
                'issue': f'Consumption prediction error is high ({consumption_error:.1f}%)',
                'suggestion': 'Update hourly consumption pattern based on historical data'
            })
        
        decision_accuracy = analysis['charge_decisions'].get('accuracy_pct')
        if decision_accuracy and decision_accuracy < 70:
            suggestions.append({
                'component': 'optimization_logic',
                'issue': f'Charge decisions only {decision_accuracy:.0f}% accurate',
                'suggestion': 'Review charging threshold (currently 50p savings) or peak coverage requirements'
            })
        
        cost_error = analysis['cost_prediction_accuracy'].get('mean_error_gbp')
        if cost_error and cost_error > 1.0:
            suggestions.append({
                'component': 'cost_model',
                'issue': f'Cost predictions off by £{cost_error:.2f} on average',
                'suggestion': 'Verify tariff rates are correct and consumption patterns match reality'
            })
        
        return suggestions


def display_on_eink(fig, use_partial=True):
    """
    Display matplotlib figure on e-ink display
    Optimized for clean black/white rendering
    """
    
    # Render figure to PIL Image
    fig.canvas.draw()
    data = np.frombuffer(fig.canvas.tostring_rgb(), dtype=np.uint8)
    data = data.reshape(fig.canvas.get_width_height()[::-1] + (3,))
    
    img = Image.fromarray(data)
    img = img.resize((WIDTH, HEIGHT), Image.Resampling.NEAREST)  # No anti-aliasing
    
    # Convert to pure black and white with dithering
    img_gray = img.convert('L')
    img_bw = img_gray.convert('1', dither=Image.Dither.FLOYDSTEINBERG)
    
    epd = epd2in7_V2.EPD()
    
    try:
        epd.init()
        
        update_count_file = '/tmp/epd_update_count.txt'
        try:
            with open(update_count_file, 'r') as f:
                count = int(f.read())
        except:
            count = 0
        
        count += 1
        
        if count >= 6 or not use_partial:
            print("Full refresh...")
            epd.Clear()
            epd.display(epd.getbuffer(img_bw))
            count = 0
        else:
            print("Partial refresh...")
            epd.displayPartial(epd.getbuffer(img_bw))
        
        with open(update_count_file, 'w') as f:
            f.write(str(count))
            
    except Exception as e:
        print(f"Display error: {e}")
    finally:
        epd.sleep()
    
    plt.close(fig)


def save_figure_preview(fig, filename):
    """Save figure as PNG for preview/testing"""
    fig.canvas.draw()
    data = np.frombuffer(fig.canvas.tostring_rgb(), dtype=np.uint8)
    data = data.reshape(fig.canvas.get_width_height()[::-1] + (3,))
    img = Image.fromarray(data)
    img = img.resize((WIDTH, HEIGHT))
    img_gray = img.convert('L')
    img_gray.save(filename)
    print(f"Preview saved to {filename}")

def setup_eink_style():
    """Configure matplotlib for e-ink display"""
    plt.rcParams.update({
        'lines.antialiased': False,
        'text.antialiased': False,
        'patch.antialiased': False,
        'lines.linewidth': 2,
        'axes.linewidth': 2,
        'font.size': 10,
        'axes.edgecolor': 'black',
        'text.color': 'black',
        'axes.labelcolor': 'black',
        'xtick.color': 'black',
        'ytick.color': 'black',
    })
